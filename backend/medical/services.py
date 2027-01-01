"""خدمات القطاع الطبي — كل ترحيل يمر عبر post_journal أو حركة خزينة.

قواعد ثابتة: لا حذف صامت؛ العكس بقيد عكسي أو بحركة خزينة عكسية فقط؛
كل تحصيل يُرفض عند تجاوز المستحق؛ كل مستند يتحقق من الفترة المفتوحة
عبر post_journal نفسه.

قرارات تصميمية موثّقة:
  - صرف الروشتة يرفض الذرة كاملة إن نقص مخزون أي صنف مخزّن — لا صرف
    جزئي ولا صرف وهمي؛ السطور الخارجية (بلا منتج) لا تلمس المخزون.
  - عكس فاتورة الزيارة لا يعيد الأدوية للمخزون (صُرفت للمريض فعلًا) ولا
    يعكس قيد تكلفة البضاعة — يعكس قيد الإيراد/الذمم فقط.
  - نسبة تغطية التأمين تُلتقط من ملف المريض وقت ترحيل الفاتورة وتُحفظ
    عليها؛ أي تغيير لاحق في الملف لا يغيّر فاتورة مرحّلة.
  - المبلغ المرفوض من مطالبة التأمين يعود ذمة على المريض بقيد إعادة
    تصنيف (مدين 1100 / دائن 1120) — لا شطب صامت أبدًا.
"""

import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import connection, transaction
from django.db.models import Max, Sum

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import (
    customer_control_account,
    insurance_receivable_account,
    get_or_create_account,
    input_vat_account,
    linked_account,
    period_open_for,
    post_journal,
    resolve_tree_account,
    reverse_journal,
)
from audit.decorators import audited
from audit.services import log_action
from core.numbering import assert_not_before_last_numbered, assign_number, display_number
from core.services import next_number
from retail.accounts import ProductAccountResolver, distribute_total
from retail.costing import consume_stock
from retail.models import Product, Stock, StockCostLayer
from retail.tracking import consume_batch_fifo, consume_tracked_stock
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from .audit_trail import (
    APPOINTMENT_AUDIT_FIELDS,
    INSURANCE_CLAIM_AUDIT_FIELDS,
    INSURANCE_OPENING_AUDIT_FIELDS,
    LAB_ORDER_AUDIT_FIELDS,
    PRESCRIPTION_AUDIT_FIELDS,
    VISIT_AUDIT_FIELDS,
    VISIT_INVOICE_AUDIT_FIELDS,
    VISIT_PAYMENT_AUDIT_FIELDS,
    appointment_label,
    claim_created,
    claim_decided,
    claim_decision_action,
    claim_settled,
    invoice_posted,
    payment_created,
    payment_label,
    prescription_label,
)
from .models import (
    Appointment,
    ClaimsProvision,
    InsuranceClaim,
    InsuranceOpeningReceivable,
    LabOrder,
    MedicalInvoiceAdjustment,
    MedicalInvoiceAdjustmentItem,
    PatientAdvance,
    PatientAdvanceAllocation,
    PatientAdvanceRefund,
    PatientPackage,
    PatientPackageConsumption,
    Prescription,
    PrescriptionLine,
    Visit,
    VisitInvoice,
    VisitInvoiceLine,
    VisitPayment,
)
from core.clock import today as clock_today

CENT = Decimal("0.01")
# مصدر قيد شطب الأدوية المصروفة عند عكس فاتورة زيارة (MD-01).
MEDICINE_WRITEOFF_SOURCE = "medicine_writeoff"
APPOINTMENT_ACTIVE = (
    Appointment.Status.BOOKED,
    Appointment.Status.CONFIRMED,
)


def _next_number(company, counter_field: str, prefix: str) -> str:
    """ترقيم عبر عدّاد Sequence المركزي (قفل صف النوع وحده)."""
    return next_number(company, counter_field, prefix)


def _accounts(company):
    """حسابات القطاع الطبي الثابتة — تُنشأ عند الحاجة لشركات أُنشئت قبل إضافتها.

    حسابا المخزون وتكلفة المبيعات **ليسا** هنا: الدواء يُقيَّد على حساب
    صنفه (منتج ← فئة ← ١٢٠٠/٥٠٠٠ الافتراضي) عبر `ProductAccountResolver`،
    فدواء في فئة «مخزون مواد طبية» لا تُقيَّد تكلفته على ١٢٠٠ الجذر.
    وحساب الضريبة يأتي من ربط إعدادات المحاسبة (`input_vat_account`) قبل
    الكود القياسي ٢١٠٠.
    """
    return {
        "receivable": customer_control_account(company),
        "insurance_receivable": insurance_receivable_account(company),
        "revenue": get_or_create_account(company, "4310"),
        "tax": input_vat_account(company),
        # شطب دواء صُرف ثم أُلغيت فاتورته (MD-01) — خسارة مسماة،
        # لا تبقى تكلفة الدواء داخل 5000 بلا تفسير.
        "medicine_writeoff": get_or_create_account(company, "5700"),
    }


def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value if value is not None else "0"))
    except (InvalidOperation, ValueError):
        raise ValueError("قيمة رقمية غير صحيحة.") from None
    # Decimal يقبل NaN وInfinity: NaN يفجّر المقارنة بـ500، وInfinity
    # يُخزَّن في الفاتورة ويُفسد إجماليها.
    if not amount.is_finite():
        raise ValueError("قيمة رقمية غير صحيحة.")
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# حدود الفرع
# ---------------------------------------------------------------------------


def assert_branch_in_scope(record, branch, label):
    """سجل تابع لفرع آخر خارج نطاق المستخدم المحدود بفرع — يُرفض.

    branch=None تعني «كل الفروع» (مدير الشركة/branch:all) فتمر، كما في
    write_branch_from_request. السجل بلا فرع (قديم غير منسوب) يمر كما
    يظهر في قوائم كل الفروع.
    """
    if branch is None or record is None:
        return
    record_branch_id = getattr(record, "branch_id", None)
    if record_branch_id is not None and record_branch_id != branch.pk:
        raise ValueError(f"{label} تابع لفرع آخر خارج نطاقك.")


def assert_visit_branch_scope(*, branch, doctor=None, scope=None):
    """حدود الفرع لزيارة: الفرع داخل نطاق المستخدم، والطبيب من الفرع نفسه.

    طبيب من فرع آخر كان يُقبل ما دام في الشركة نفسها، فتُكتب زيارة
    فرع على طبيب فرع آخر وتظهر في تقارير غير فرعها. ملف المريض نفسه
    للشركة كلها، والزيارة في فرع هي ما يجعل الملف ظاهرًا له.
    """
    if branch is None:
        raise ValueError("اختر الفرع.")
    if scope is not None and branch.pk != scope.pk:
        raise ValueError("لا يمكن تسجيل زيارة في فرع آخر خارج نطاقك.")
    if doctor is not None and doctor.branch_id is not None and doctor.branch_id != branch.pk:
        raise ValueError("الطبيب تابع لفرع آخر غير فرع الزيارة.")


# ---------------------------------------------------------------------------
# المواعيد
# ---------------------------------------------------------------------------


def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


DOCTOR_UNAVAILABLE_STATUSES = ("resigned", "retired", "suspended")


def assert_doctor_bookable(doctor, *, label="الطبيب"):
    """طبيب مستقيل/معاش/موقوف لا يُحجز له موعد ولا تُنسب له زيارة (M-079)."""
    status = getattr(doctor, "status", None)
    if status in DOCTOR_UNAVAILABLE_STATUSES:
        raise ValueError(
            f"{label} {doctor.full_name_ar} حالته «{doctor.get_status_display()}» — لا مواعيد ولا زيارات جديدة له."
        )


def check_patient_free(*, company, patient, start, duration_minutes, exclude_id=None) -> None:
    """يرفض موعدين متداخلين لنفس المريض (حجز مزدوج) — M-079.

    الفحص كان على الطبيب وحده، فالمريض نفسه يُحجز مرتين في نفس الوقت عند
    طبيبين، فيحضر أحدهما ويضيع الآخر.
    """
    from datetime import timedelta

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            [f"medical-appointment-patient:{company.pk}:{patient.pk}"],
        )
    end = start + timedelta(minutes=duration_minutes)
    qs = Appointment.objects.filter(company=company, patient=patient, status__in=APPOINTMENT_ACTIVE)
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    for other in qs:
        other_end = other.appointment_date + timedelta(minutes=other.duration_minutes)
        if _overlaps(start, end, other.appointment_date, other_end):
            raise ValueError(
                f"للمريض {patient.name} موعد آخر في نفس الفترة ({other.appointment_date:%Y-%m-%d %H:%M}) — لا حجز مزدوج."
            )


@transaction.atomic
def check_doctor_free(*, company, doctor, start, duration_minutes, exclude_id=None) -> None:
    """يرفض حجزًا يتداخل مع موعد فعّال لنفس الطبيب.

    قفل advisory على (الشركة، الطبيب) يُحتجز حتى نهاية المعاملة
    الخارجية (إنشاء/تعديل الموعد) فيتسلسل الحجزان المتزامنان لنفس
    الطبيب: الثاني ينتظر التزام الأول ثم يرى موعده فيُرفض، بدل أن
    يمر الفحصان معًا قبل أن يلتزم أيٌّ منهما.
    """
    from datetime import timedelta

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            [f"medical-appointment:{company.pk}:{doctor.pk}"],
        )
    end = start + timedelta(minutes=duration_minutes)
    qs = Appointment.objects.filter(
        company=company,
        doctor=doctor,
        status__in=APPOINTMENT_ACTIVE,
    )
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    for other in qs:
        other_end = other.appointment_date + timedelta(minutes=other.duration_minutes)
        if _overlaps(start, end, other.appointment_date, other_end):
            raise ValueError(
                f"الطبيب {doctor.full_name_ar} لديه موعد متداخل "
                f"({other.appointment_date:%Y-%m-%d %H:%M} — "
                f"{other_end:%H:%M})."
            )


@transaction.atomic
@audited(
    action="confirm",
    resource_type="appointment",
    document=Appointment,
    source="appointment_id",
    fields=APPOINTMENT_AUDIT_FIELDS,
    label=appointment_label,
)
def confirm_appointment(appointment_id, *, company, actor=None) -> Appointment:
    appt = Appointment.objects.select_for_update().get(pk=appointment_id, company=company)
    if appt.status != Appointment.Status.BOOKED:
        raise ValueError("لا يمكن تأكيد موعد ليس محجوزًا.")
    appt.status = Appointment.Status.CONFIRMED
    appt.save(update_fields=("status",))
    return appt


@transaction.atomic
@audited(
    action="cancel",
    resource_type="appointment",
    document=Appointment,
    source="appointment_id",
    fields=APPOINTMENT_AUDIT_FIELDS,
    label=appointment_label,
)
def cancel_appointment(appointment_id, *, company, actor=None) -> Appointment:
    """إلغاء موعد — مرفوض إن اكتمل (له زيارة) أو أُلغي من قبل."""
    appt = Appointment.objects.select_for_update().get(pk=appointment_id, company=company)
    if appt.status == Appointment.Status.COMPLETED:
        raise ValueError("لا يمكن إلغاء موعد مكتمل — له زيارة مسجلة.")
    if appt.status not in APPOINTMENT_ACTIVE:
        raise ValueError("لا يمكن إلغاء موعد في هذه الحالة.")
    appt.status = Appointment.Status.CANCELLED
    appt.save(update_fields=("status",))
    return appt


@transaction.atomic
@audited(
    action="update",
    resource_type="appointment",
    document=Appointment,
    source="appointment_id",
    fields=APPOINTMENT_AUDIT_FIELDS,
    label=appointment_label,
    details=lambda before, after, result: {"event": "no_show"},
)
def mark_no_show(appointment_id, *, company, actor=None) -> Appointment:
    appt = Appointment.objects.select_for_update().get(pk=appointment_id, company=company)
    if appt.status not in APPOINTMENT_ACTIVE:
        raise ValueError("لا يمكن تسجيل عدم حضور لموعد في هذه الحالة.")
    appt.status = Appointment.Status.NO_SHOW
    appt.save(update_fields=("status",))
    return appt


# ---------------------------------------------------------------------------
# الزيارات
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="create",
    resource_type="visit",
    document=Visit,
    fields=VISIT_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
)
def create_visit(
    *,
    company,
    branch,
    patient,
    doctor,
    visit_date,
    appointment=None,
    diagnosis_code="",
    diagnosis="",
    temperature=None,
    pulse=None,
    blood_pressure="",
    weight_kg=None,
    notes="",
    user=None,
    branch_scope=None,
) -> Visit:
    """إنشاء زيارة — موعد واحد له زيارة واحدة فقط؛ الزيارة بلا موعد دخول مباشر."""
    # حدود الشركة: لا زيارة لمريض/طبيب/فرع/موعد من شركة أخرى.
    for obj, label in (
        (patient, "المريض"),
        (doctor, "الطبيب"),
        (branch, "الفرع"),
        (appointment, "الموعد"),
    ):
        if obj is not None and getattr(obj, "company_id", None) != company.pk:
            raise ValueError(f"{label} تابع لشركة أخرى.")
    # حدود الفرع: فرع المستخدم، وفرع الطبيب والمريض نفسه — تُفحص في
    # الخدمة لا في الواجهة وحدها فلا يدخلها مسار آخر.
    assert_visit_branch_scope(branch=branch, doctor=doctor, scope=branch_scope)
    # MED-M9: زيارة بتاريخ فترة مقفلة تُقبل ثم لا يمكن فوترتها ولا صرف
    # روشتتها — تُرفض من المصدر.
    if visit_date is not None and not period_open_for(company, visit_date):
        raise ValueError("تاريخ الزيارة في فترة محاسبية مقفلة — سجّل الزيارة في فترة مفتوحة.")
    if appointment is not None:
        locked = Appointment.objects.select_for_update().get(pk=appointment.pk)
        if locked.status not in APPOINTMENT_ACTIVE:
            raise ValueError("لا يمكن إنشاء زيارة من موعد في هذه الحالة.")
        if locked.patient_id != patient.pk:
            raise ValueError("الموعد لمريض آخر — لا يمكن إنشاء الزيارة منه.")
        if locked.doctor_id != doctor.pk:
            raise ValueError("الموعد لطبيب آخر — لا يمكن إنشاء الزيارة منه.")
        if hasattr(locked, "visit"):
            raise ValueError("هذا الموعد له زيارة بالفعل.")
    visit = Visit.objects.create(
        company=company,
        branch=branch,
        number=_next_number(company, "visit_counter", "VST"),
        patient=patient,
        appointment=appointment,
        doctor=doctor,
        visit_date=visit_date,
        diagnosis_code=diagnosis_code,
        diagnosis=diagnosis,
        temperature=temperature,
        pulse=pulse,
        blood_pressure=blood_pressure,
        weight_kg=weight_kg,
        notes=notes,
        created_by=user,
    )
    if appointment is not None:
        locked.status = Appointment.Status.COMPLETED
        locked.save(update_fields=("status",))
    return visit


@transaction.atomic
@audited(
    action="cancel",
    resource_type="visit",
    document=Visit,
    source="visit_id",
    fields=VISIT_AUDIT_FIELDS,
    label_field="number",
)
def cancel_visit(visit_id, *, company, actor=None) -> Visit:
    """إلغاء زيارة — مرفوضة بعد الفوترة أو تنفيذ خدمة عليها.

    فحص صدرت نتيجته أو دواء صُرف من المخزون خدمة منفذة لها إيراد
    مستحق (وتكلفة مرحّلة للدواء)؛ إلغاء الزيارة بعدها كان يُسقط
    الإيراد ويترك التكلفة بلا مقابل، ولا تعود الزيارة قابلة للفوترة.
    تُقفل صفوف الفحوصات والروشتة قبل الفحص حتى لا يسبق تسجيلُ نتيجة
    أو صرفٌ متزامن الإلغاءَ فيمرّا معًا.
    """
    visit = Visit.objects.select_for_update().get(pk=visit_id, company=company)
    if visit.status == Visit.Status.BILLED:
        raise ValueError("لا يمكن إلغاء زيارة تمت فوترتها — اعكس فاتورتها أولًا.")
    if visit.status == Visit.Status.CANCELLED:
        raise ValueError("الزيارة ملغاة بالفعل.")
    lab_orders = list(LabOrder.objects.select_for_update().filter(visit=visit).order_by("id"))
    if any(order.status == LabOrder.Status.RESULT_READY for order in lab_orders):
        raise ValueError("لا يمكن إلغاء زيارة بها فحص صدرت نتيجته — فوتر الزيارة أولًا.")
    prescription = Prescription.objects.select_for_update().filter(visit=visit).first()
    if prescription is not None and prescription.lines.filter(dispensed=True).exists():
        raise ValueError("لا يمكن إلغاء زيارة صُرف لها دواء من المخزون — فوتر الزيارة أولًا.")
    # فاتورة مسودة غير معكوسة تبقى قابلة للترحيل بعد الإلغاء، فيلزم
    # عكسها أولًا — نفس قاعدة ensure_visit_accepts_prescription.
    invoice = VisitInvoice.objects.select_for_update().filter(visit=visit).first()
    if invoice is not None and invoice.status != VisitInvoice.Status.REVERSED:
        raise ValueError("للزيارة فاتورة غير معكوسة — اعكس فاتورتها أولًا ثم ألغِ الزيارة.")
    visit.status = Visit.Status.CANCELLED
    visit.save(update_fields=("status",))
    return visit


# ---------------------------------------------------------------------------
# الروشتات والصرف
# ---------------------------------------------------------------------------


def ensure_visit_accepts_prescription(visit) -> None:
    """يمنع إنشاء/تعديل/صرف روشتة لزيارة ملغاة أو مفوترة.

    فاتورة الزيارة تلتقط سطور الأدوية المصروفة لحظة إنشائها، فصرف
    دواء بعد وجود فاتورة (مسودة أو مرحّلة) يرحّل تكلفته بلا إيراد
    مقابل على تلك الفاتورة. بعد عكس الفاتورة تعود الزيارة مفتوحة
    ويُسمح بالصرف، وإعادة إصدار الفاتورة تلتقط السطور المصروفة.
    يُستدعى داخل معاملة بعد قفل صف الزيارة (وقفل الفاتورة إن وجدت)
    حتى لا يسبق ترحيل/عكس متزامن الفحص.
    """
    if visit.status == Visit.Status.CANCELLED:
        raise ValueError("الزيارة ملغاة — لا روشتات جديدة ولا صرف عليها.")
    invoice = VisitInvoice.objects.select_for_update().filter(visit=visit).first()
    if invoice is not None and invoice.status != VisitInvoice.Status.REVERSED:
        raise ValueError("الزيارة مفوترة بالفعل — اعكس فاتورتها أولًا ثم اصرف وأعد إصدارها.")


@transaction.atomic
@audited(
    action="post",
    resource_type="prescription",
    document=Prescription,
    source="prescription_id",
    fields=PRESCRIPTION_AUDIT_FIELDS,
    label=prescription_label,
)
class MissingBatchLayersWarning(ValueError):
    """صرف فيه تشغيلة بلا طبقات تكلفة — يحتاج تأكيدًا صريحًا.

    رسالة واحدة واضحة للـAPI (400) فيها أسماء التشغيلات، فالشاشة تعرضها
    وتطلب تأكيدًا، ثم تعيد الطلب بـconfirm_missing_batch_layers=True.
    """

    def __init__(self, batches):
        self.batches = batches
        names = "، ".join(f"{row['batch_number']} ({row['medicine_name']})" for row in batches)
        super().__init__(f"التشغيلات التالية بلا طبقات تكلفة: {names} — أكّد الصرف للمتابعة.")


def pending_batch_layers_missing(company, branch, lines) -> list:
    """التشغيلات اللي هتُصرف بلا أي طبقة تكلفة — **قبل** الصرف لا بعده.

    نفس اختيار الصرف (تشغيلات الفرع غير المنتهية، أقدم صلاحية أولًا) بلا
    استهلاك ولا قيود. تستخدمها الشاشة لتحذير المستخدم قبل الترحيل،
    ويستخدمها الصرف ليرفض المرور بلا تأكيد صريح — فلا يخرج دواء بتشغيلة
    مجهولة التكلفة من غير ما حد يشوفها.
    """
    from retail.models import ProductBatch

    missing = []
    for line in lines:
        if getattr(line.product, "tracking_mode", None) != Product.TrackingMode.BATCH:
            continue
        batches = list(
            ProductBatch.objects.filter(company=company, branch=branch, product=line.product, quantity__gt=0).order_by(
                "expiry_date", "id"
            )
        )
        batches = [batch for batch in batches if not batch.is_expired_on(clock_today())]
        remaining = line.quantity
        for batch in batches:
            if remaining <= 0:
                break
            take = min(batch.quantity, remaining)
            remaining -= take
            if not StockCostLayer.objects.filter(
                company=company, branch=branch, product=line.product, batch=batch
            ).exists():
                missing.append(
                    {
                        "line": line.pk,
                        "medicine_name": line.medicine_name,
                        "batch_id": batch.pk,
                        "batch_number": batch.batch_number,
                        "quantity": str(take),
                    }
                )
    return missing


def dispense_prescription(prescription_id, *, company, actor=None) -> Prescription:
    """صرف روشتة: استهلاك الأصناف المخزّنة من المخزون بتكلفة محرك الجرد
    + قيد مدين حساب تكلفة الصنف / دائن حساب مخزون الصنف (5000/1200 افتراضيًا).

    يرفض الذرة كاملة إن نقص مخزون أي صنف (المعاملة الذرية تتراجع عن كل
    شيء)؛ السطور الخارجية تُتخطى بلا أثر على المخزون.

    تاريخ القيد = تاريخ الزيارة (بند ٤٤)، لا تاريخ الإدخال: روشتة زيارة
    قديمة تُدخل متأخرًا كانت تُستهلك وتُكلَّف بتاريخ اليوم، فيقع استهلاك
    المخزون وتكلفته في فترة غير فترتهما (وتُشوَّه تقارير المخزون والتكلفة
    لشهرين: شهر الزيارة ناقص وشهر الإدخال زائد). التاريخ يُفحص قبل أي
    استهلاك: إن كانت فترته مقفلة أو لا تغطيها فترة مفتوحة يُرفض الصرف
    كله برسالته ولا يُستهلك شيء."""
    # ترتيب الأقفال: الزيارة ثم الروشتة ثم الفاتورة — نفس ترتيب
    # إلغاء الزيارة وإنشاء فاتورتها، فلا جمود مع عملية متزامنة.
    visit_id = (
        Prescription.objects.filter(pk=prescription_id, company=company).values_list("visit_id", flat=True).first()
    )
    if visit_id is None:
        raise Prescription.DoesNotExist("الروشتة غير موجودة.")
    visit = Visit.objects.select_for_update().get(pk=visit_id, company=company)
    rx = (
        Prescription.objects.select_for_update()
        .select_related(
            "company",
            "visit",
        )
        .get(pk=prescription_id, company=company)
    )
    if rx.status != Prescription.Status.DRAFT:
        raise ValueError("لا يمكن صرف روشتة ليست مسودة.")
    ensure_visit_accepts_prescription(visit)
    lines = list(rx.lines.select_related("product").order_by("id"))
    # التشغيلات بلا طبقات تكلفة تُصرف (قاعدة المقاولات) وتُعلَّم على البند
    # وفي التدقيق. التحذير والتأكيد قبل الصرف مسؤوليتهما طبقة الـAPI
    # (dispense_precheck + confirm_missing_batch_layers) لأن حارس التدقيق
    # هنا يقرأ المستند الناتج ولا يصلح معه رفع استثناء قبل الاستهلاك.
    if not lines:
        raise ValueError("الروشتة بلا سطور — أضف أدوية أولًا.")
    if any(l.product_id and l.external for l in lines):
        raise ValueError("سطر دواء خارجي مرتبط بمنتج من المخزون — صحّح السطر أولًا.")
    stocked = [l for l in lines if l.product_id and not l.external]
    if not stocked:
        # روشتة خارجية بالكامل — لا مخزون ولا قيد، لكنها تُسجَّل مصروفة جزئيًا.
        rx.status = Prescription.Status.PARTIAL
        rx.save(update_fields=("status",))
        return rx
    # تحقق مسبق من إجمالي كل صنف عبر مخازن الفرع قبل أي استهلاك.
    required_by_product = {}
    for line in stocked:
        if line.quantity <= 0:
            raise ValueError(f"كمية السطر {line.medicine_name} يجب أن تكون أكبر من صفر.")
        required_by_product[line.product_id] = required_by_product.get(line.product_id, Decimal("0")) + line.quantity
    available_by_product = {
        row["product_id"]: row["total"] or Decimal("0")
        for row in Stock.objects.filter(
            company=rx.company,
            branch=visit.branch,
            product_id__in=required_by_product,
        )
        .values("product_id")
        .annotate(total=Sum("quantity"))
    }
    for line in stocked:
        available = available_by_product.get(line.product_id, Decimal("0"))
        if available < required_by_product[line.product_id]:
            raise ValueError(
                f"الكمية المتاحة من {line.medicine_name} غير كافية "
                f"(المتاح {available}، المطلوب {required_by_product[line.product_id]}) — لم يُصرف شيء."
            )
    # تاريخ الصرف = تاريخ الزيارة (بند ٤٤) — حركة المخزون وقيد التكلفة
    # معًا على فترة الزيارة. الحارس قبل الاستهلاك: فترة مقفلة ترفض الصرف
    # كله بلا أثر، فالإدخال المتأخر لا يكتب في سنة أُقفلت.
    dispensed_on = visit.visit_date
    if not period_open_for(rx.company, dispensed_on):
        raise ValueError(
            f"تاريخ الزيارة {dispensed_on} داخل فترة مقفلة أو لا تغطيها فترة محاسبية مفتوحة — "
            "لم يُصرف شيء. افتح فترة الزيارة أو صحّح تاريخ الزيارة."
        )
    # الحسابات تُحلّ لكل سطر عبر ProductAccountResolver؛ النداء باقٍ كتحقّق مبكر.
    _accounts(rx.company)
    total_cost = Decimal("0")
    issued_serials = {}
    for line in stocked:
        # الصرف من كل مخازن الفرع عند تقسيم الرصيد؛ الافتراضي أولًا.
        remaining = line.quantity
        missing_batches = []
        cost = Decimal("0")
        stock_rows = list(
            Stock.objects.select_for_update(of=("self",))
            .filter(company=rx.company, branch=visit.branch, product=line.product, quantity__gt=0)
            .select_related("warehouse")
            .order_by("-warehouse__is_default", "warehouse_id", "id")
        )
        tracking_mode = getattr(line.product, "tracking_mode", None)
        if tracking_mode == Product.TrackingMode.BATCH:
            # التشغيلات تُصرف أولًا (أقدم صلاحية، بلا منتهية)، ثم تُحمَّل
            # التكلفة على طبقات كل تشغيلة في مخازن الفرع. الصرف بلا وسم
            # تشغيلة كان يحمّل التكلفة على أقدم طبقة في المخزن أياً كانت
            # تشغيلتها، فيختلف COGS عن قيمة التشغيلة المصروفة فعلًا.
            consumed = consume_batch_fifo(
                company=rx.company,
                branch=visit.branch,
                product=line.product,
                quantity=line.quantity,
                skip_expired=True,
            )
            for batch, batch_quantity in consumed:
                # تشغيلة بلا أي طبقة تكلفة (استلام خارج محرك التكلفة أو
                # بيانات قديمة): تُستهلك طبقات المخزن العامة وتُعلَّم
                # الشريحة — نفس قاعدة المقاولات، فلا يبقى الدواء غير قابل
                # للصرف ولا يمرّ الخلط صامتًا.
                batch_has_layers = StockCostLayer.objects.filter(
                    company=rx.company, branch=visit.branch, product=line.product, batch=batch
                ).exists()
                if not batch_has_layers:
                    missing_batches.append(
                        {
                            "batch_id": batch.pk,
                            "batch_number": batch.batch_number,
                            "quantity": str(batch_quantity),
                        }
                    )
                batch_remaining = batch_quantity
                for stock in stock_rows:
                    if batch_remaining <= 0:
                        break
                    take = min(batch_remaining, stock.quantity)
                    if take <= 0:
                        continue
                    # النوع SALE مقصود ومُبقى (MD-03): لا تقرير مبيعات يقرأ
                    # حركات SALE كلها — تقارير المبيعات تُبنى من بنود فواتير
                    # البيع المرحّلة ومن مردوداتها، ودفتر حركة المخزون يعرض
                    # الحركة بنوعها، فصرف الدواء لا يُحتسب بيعًا لم يُفوتر.
                    cost += consume_stock(
                        company=rx.company,
                        branch=visit.branch,
                        product=line.product,
                        quantity=take,
                        kind="SALE",
                        source_type="prescription_line",
                        source_id=line.pk,
                        created_by=actor,
                        warehouse=stock.warehouse,
                        # بند ٤٤: حركة المخزون بتاريخ الزيارة كذلك — القيد
                        # وحده لم يكن كافيًا، والحركة كانت تسقط على تاريخ
                        # الإنشاء (اليوم) فتختلف تقارير المخزون عن الدفتر.
                        movement_date=dispensed_on,
                        **({} if not batch_has_layers else {"batch": batch}),
                    )
                    stock.quantity -= take
                    batch_remaining -= take
                if batch_remaining > 0:
                    raise ValueError(
                        f"طبقات تكلفة التشغيلة {batch.batch_number} من {line.medicine_name} "
                        f"لا تغطي المصروف ({batch_remaining} بلا طبقة) — لم يُصرف شيء."
                    )
            remaining = Decimal("0")
        else:
            for stock in stock_rows:
                if remaining <= 0:
                    break
                take = min(remaining, stock.quantity)
                cost += consume_stock(
                    company=rx.company,
                    branch=visit.branch,
                    product=line.product,
                    quantity=take,
                    kind="SALE",
                    source_type="prescription_line",
                    source_id=line.pk,
                    created_by=actor,
                    warehouse=stock.warehouse,
                    movement_date=dispensed_on,
                )
                remaining -= take
        if remaining > 0:
            raise ValueError(f"الكمية المتاحة من {line.medicine_name} غير كافية — لم يُصرف شيء.")
        # دواء متتبع: الصرف يمرّ على تشغيلات الفرع غير المنتهية أو على
        # سيريالاته المتاحة ويعلّمها مصروفة — لا صرف من تشغيلة منتهية
        # ولا سيريال يبقى «متاحًا» بعد خروجه للمريض.
        # المتتبع بالتشغيلة استُهلك فوق بالتفصيل، فلا يُستهلك تاني هنا؛
        # المتتبع بالسيريال يمر على consume_tracked_stock كما هو.
        if tracking_mode == Product.TrackingMode.BATCH:
            issued_serials[line.pk] = []
        else:
            issued_serials[line.pk] = consume_tracked_stock(
                company=rx.company,
                branch=visit.branch,
                product=line.product,
                quantity=line.quantity,
                on_date=dispensed_on,
            )
        unit = _money(cost / line.quantity if line.quantity else Decimal("0"))
        line.unit_cost = unit
        line.total_cost = cost
        # سعر البيع وقت الصرف — تُفوتر الروشتة به وإن تغيّر سعر المنتج
        # قبل إصدار الفاتورة.
        line.unit_sale_price = _money(line.product.sale_price)
        line.dispensed = True
        line.batch_layers_missing = missing_batches
        line.has_missing_batch_layers = bool(missing_batches)
        line.save(
            update_fields=(
                "unit_cost",
                "total_cost",
                "unit_sale_price",
                "dispensed",
                "batch_layers_missing",
                "has_missing_batch_layers",
            )
        )
        if missing_batches:
            log_action(
                user=actor,
                company=rx.company,
                action="dispense_batch_layers_missing",
                resource_type="prescription_line",
                object_id=line.pk,
                label=f"صرف تشغيلة بلا طبقات تكلفة — {line.medicine_name}",
                details={
                    "batches": missing_batches,
                    "visit": visit.number,
                    "warning_shown": True,
                    "warning_confirmed": True,
                },
            )
        total_cost += cost
    if total_cost > 0:
        # تكلفة كل سطر على حساب تكلفة صنفه، والمخزون على حساب مخزون صنفه:
        # القيد كان على 5000/1200 المحفورين، فصنف له حساب مخصص (أو فئة لها
        # حساب) تُقيَّد تكلفته على الجذر — والحساب المخصص يبقى صفرًا فيظهر
        # COGS أقل وقيمة مخزون أكبر مما هما عليه فعلًا.
        resolver = ProductAccountResolver(rx.company)
        cost_entries = [(line.product, line.total_cost or Decimal("0")) for line in stocked]
        post_journal(
            company=rx.company,
            entry_date=dispensed_on,
            description=f"صرف أدوية — زيارة {visit.number}",
            lines=[
                *resolver.lines(cost_entries, field="cogs_account", side="debit", branch=visit.branch),
                *resolver.lines(cost_entries, field="inventory_account", side="credit", branch=visit.branch),
            ],
            source_type="prescription_dispense",
            source_id=rx.pk,
            created_by=actor,
            branch=visit.branch,
        )
    for line in stocked:
        numbers = issued_serials.get(line.pk) or []
        if numbers:
            log_action(
                user=actor,
                company=rx.company,
                action="dispense_serials",
                resource_type="prescription_line",
                object_id=line.pk,
                label=f"صرف سيريالات — {line.medicine_name}",
                details={"serials": numbers, "visit": visit.number},
            )
    has_external = any(l.external or not l.product_id for l in lines)
    rx.status = Prescription.Status.PARTIAL if has_external else Prescription.Status.DISPENSED
    rx.save(update_fields=("status",))
    return rx


# ---------------------------------------------------------------------------
# طلبات الفحوصات
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="update",
    resource_type="lab_order",
    document=LabOrder,
    source="order_id",
    fields=LAB_ORDER_AUDIT_FIELDS,
    label_field="test_name",
)
def record_lab_result(order_id, result_text, attachment_ref="", *, company, actor=None) -> LabOrder:
    order = LabOrder.objects.select_for_update().get(pk=order_id, company=company)
    # التصحيح قبل الفوترة مسموح: النتيجة تُقرأ وتُصحَّح، والقيد في التدقيق
    # يحفظ القيمتين. بعد الفوترة يُرفض أدناه (M-078).
    if order.status not in (LabOrder.Status.ORDERED, LabOrder.Status.RESULT_READY):
        raise ValueError("لا يمكن تسجيل نتيجة لفحص في هذه الحالة.")
    # الفاتورة تلتقط الفحوصات ذات النتيجة وقت إنشائها فقط؛ نتيجة تُسجَّل بعد
    # وجود فاتورة غير معكوسة لا تدخلها أبدًا — إيراد/تكلفة يضيع بصمت.
    if order.visit_id is not None:
        invoice = VisitInvoice.objects.select_for_update().filter(visit_id=order.visit_id).first()
        if invoice is not None and invoice.status != VisitInvoice.Status.REVERSED:
            raise ValueError("الزيارة مفوترة — اعكس فاتورتها وأعد إصدارها لتشمل نتيجة الفحص.")
    result_text = (result_text or "").strip() or (order.result_text or "").strip()
    attachment_ref = (attachment_ref or "").strip() or (order.attachment_ref or "").strip()
    if not result_text and not attachment_ref:
        raise ValueError("تسجيل نتيجة الفحص يحتاج نص النتيجة أو مرجع مرفق.")
    order.result_text = result_text
    order.attachment_ref = attachment_ref
    order.status = LabOrder.Status.RESULT_READY
    order.save(update_fields=("result_text", "attachment_ref", "status"))
    return order


@transaction.atomic
@audited(
    action="cancel",
    resource_type="lab_order",
    document=LabOrder,
    source="order_id",
    fields=LAB_ORDER_AUDIT_FIELDS,
    label_field="test_name",
)
def cancel_lab_order(order_id, *, company, actor=None) -> LabOrder:
    """إلغاء طلب فحص — مرفوض إن كانت الزيارة مفوترة (الفحص على الفاتورة)."""
    order = LabOrder.objects.select_for_update().select_related("visit").get(pk=order_id, company=company)
    if order.status == LabOrder.Status.CANCELLED:
        raise ValueError("طلب الفحص ملغي بالفعل.")
    if order.status == LabOrder.Status.RESULT_READY:
        raise ValueError("لا يمكن إلغاء فحص صدرت نتيجته.")
    visit = order.visit
    if hasattr(visit, "invoice") and visit.invoice.status == VisitInvoice.Status.POSTED:
        raise ValueError("لا يمكن إلغاء فحص مفوتر — اعكس فاتورة الزيارة أولًا.")
    order.status = LabOrder.Status.CANCELLED
    order.save(update_fields=("status",))
    return order


# ---------------------------------------------------------------------------
# فواتير الزيارات
# ---------------------------------------------------------------------------


def invoice_lines_total(invoice: VisitInvoice) -> Decimal:
    total = invoice.lines.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return _money(total)


def refresh_visit_invoice_totals(invoice):
    adjustments = list(invoice.adjustments.all()) if invoice.pk else []
    invoice.adjustments_total = _money(sum((a.signed_amount for a in adjustments), Decimal("0")))
    invoice.tax_total = _money(sum((a.signed_tax for a in adjustments), Decimal("0")))
    invoice.total_amount = _money(invoice_lines_total(invoice) + invoice.adjustments_total + invoice.tax_total)
    return invoice


@audited(
    action="update",
    resource_type="visit_invoice",
    document=VisitInvoice,
    source="invoice",
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    label_field="number",
)
def apply_visit_invoice_adjustments(invoice, adjustments=None):
    """بنود المريض المرنة كلقطات: None افتراضية، قائمة محددة، فارغة بلا بنود."""
    if invoice.status != VisitInvoice.Status.DRAFT:
        raise ValueError("لا يمكن تعديل بنود فاتورة غير مسودة.")
    gross = invoice_lines_total(invoice)
    patient_id = invoice.visit.patient_id
    if adjustments is None:
        items = list(
            MedicalInvoiceAdjustmentItem.objects.filter(
                company=invoice.company,
                patient_id=patient_id,
                is_active=True,
                apply_by_default=True,
                account__company=invoice.company,
                account__is_active=True,
            ).order_by("sort_order", "id")
        )
        chosen = [(item, None) for item in items]
    else:
        if not isinstance(adjustments, (list, tuple)):
            raise ValueError("بنود الإضافة والخصم يجب أن تكون قائمة.")
        chosen, seen = [], set()
        for entry in adjustments:
            item_id = entry.get("item") if isinstance(entry, dict) else entry
            if item_id in seen:
                raise ValueError("بند مكرر في الفاتورة.")
            seen.add(item_id)
            item = MedicalInvoiceAdjustmentItem.objects.filter(
                pk=item_id,
                company=invoice.company,
                patient_id=patient_id,
                is_active=True,
                account__company=invoice.company,
                account__is_active=True,
            ).first()
            if item is None:
                raise ValueError("بند لا يخص مريض الفاتورة أو حسابه تابع لشركة أخرى أو غير نشط.")
            chosen.append((item, entry.get("amount") if isinstance(entry, dict) else None))
    prepared = []
    for item, override in chosen:
        if override is not None:
            if isinstance(override, bool):
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
            try:
                amount = _money(override)
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.") from exc
            if not amount.is_finite():
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
        elif item.calc_type == MedicalInvoiceAdjustmentItem.CalcType.PERCENT:
            amount = _money(gross * item.value / Decimal("100"))
        else:
            amount = _money(item.value)
        if amount < 0:
            raise ValueError("مبلغ البند لا يكون سالبًا.")
        prepared.append((item, amount))
    invoice.adjustments.all().delete()
    created = [
        MedicalInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name=item.name,
            kind=item.kind,
            amount=amount,
            account=item.account,
            tax_rate=item.tax_rate,
        )
        for item, amount in prepared
    ]
    refresh_visit_invoice_totals(invoice)
    invoice.save(update_fields=("adjustments_total", "tax_total", "total_amount"))
    return created


@transaction.atomic
@audited(
    action="create",
    resource_type="visit_invoice",
    document=VisitInvoice,
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    log_document="result",
    # المسودة بلا رقم: السجل يحمل «مسودة #<المعرّف>» حتى يُرقّم عند الترحيل.
    label=lambda before, after, result: display_number(result),
)
def create_visit_invoice(
    *,
    company,
    branch,
    visit,
    invoice_date,
    examination_fee,
    notes="",
    user=None,
    adjustments=None,
    branch_scope=None,
    package=None,
) -> VisitInvoice:
    """إنشاء مسودة فاتورة زيارة — فاتورة واحدة لكل زيارة.

    السطور تُلتقط لحظة الإنشاء: رسوم الكشف + كل طلب فحص غير ملغي (بسعره)
    + كل سطر روشتة مصروف (بسعر البيع). سطور الروشتة غير المصروفة
    والأصناف الخارجية لا تُفوتر.

    بند ٥١: باقة مغطية للزيارة (``package``) تُصفّر رسوم الكشف — الزيارة
    مدفوعة مقدمًا في الباقة، والإيراد يُعترف به عند الاستهلاك. وتُربط
    الفاتورة بالباقة ليستهلك الترحيل وحدة منها (لا إيراد مزدوج)."""
    visit = Visit.objects.select_for_update().get(pk=visit.pk)
    if visit.company_id != company.pk:
        raise ValueError("الزيارة تتبع شركة أخرى.")
    # فرع الفاتورة هو فرع الزيارة نفسه، وفي نطاق المستخدم: فاتورة على
    # فرع آخر كانت تُرحّل قيدًا في فرع لا يخص الزيارة.
    if branch is None or branch.pk != visit.branch_id:
        raise ValueError("فرع الفاتورة يجب أن يطابق فرع الزيارة.")
    if branch_scope is not None and branch.pk != branch_scope.pk:
        raise ValueError("لا يمكن فوترة زيارة فرع آخر خارج نطاقك.")
    if visit.status == Visit.Status.CANCELLED:
        raise ValueError("لا يمكن فوترة زيارة ملغاة.")
    existing = getattr(visit, "invoice", None)
    if existing is not None and existing.status != VisitInvoice.Status.REVERSED:
        raise ValueError("هذه الزيارة لها فاتورة بالفعل — لا فوترة مزدوجة.")
    examination_fee = _money(examination_fee)
    if examination_fee < 0:
        raise ValueError("رسوم الكشف لا يمكن أن تكون سالبة.")
    # بند ٥١: باقة مغطية — تُفحص قبل تسعير السطور، ورسوم الكشف تصبح صفرًا
    # لأنها مدفوعة مقدمًا في الباقة (الإيراد يُعترف به عند الاستهلاك).
    if package is not None:
        if package.company_id != company.pk:
            raise ValueError("الباقة تتبع شركة أخرى.")
        if package.patient_id != visit.patient_id:
            raise ValueError("الباقة لمريض آخر — لا تُستخدم على زيارة غيره.")
        if package.status == PatientPackage.Status.REVERSED:
            raise ValueError("الباقة معكوسة — لا تُستخدم في زيارة جديدة.")
        cover_day = invoice_date or visit.visit_date
        if isinstance(cover_day, str):
            cover_day = datetime.date.fromisoformat(cover_day)
        if not package.is_usable_on(cover_day):
            raise ValueError(f"الباقة {package.number} لا تصلح لهذه الزيارة — مستهلكة أو منتهية الصلاحية أو غير نشطة.")
        examination_fee = Decimal("0")
    # MED-M8: فاتورة بتاريخ قبل الزيارة كانت تُقبل، فيُقبض عن خدمة لم تقع
    # بعد ويسبق الإيرادُ الخدمةَ في الدفاتر.
    if isinstance(invoice_date, str):
        invoice_date = datetime.date.fromisoformat(invoice_date)
    if invoice_date is not None and visit.visit_date is not None and invoice_date < visit.visit_date:
        raise ValueError(
            f"تاريخ الفاتورة ({invoice_date}) قبل تاريخ الزيارة ({visit.visit_date}) — لا تُفوتر خدمة قبل وقوعها."
        )
    # فحص «نتيجته جاهزة» بلا نص ولا مرفق (بيانات قديمة/إنشاء مباشر)
    # لا يُفوتر حتى تُسجَّل نتيجته فعلًا.
    for order in visit.lab_orders.filter(status=LabOrder.Status.RESULT_READY).order_by("id"):
        if not (order.result_text or "").strip() and not (order.attachment_ref or "").strip():
            raise ValueError(f"نتيجة الفحص «{order.test_name}» غير مسجلة — سجّل نصها أو مرفقها قبل الفوترة.")
    if existing is not None:
        # إعادة إصدار بعد العكس على السجل نفسه: تُستبدل السطور واللقطات
        # مرة واحدة فلا تتكرر الإضافات، ويبقى قيد العكس في الدفاتر.
        invoice = existing
        invoice.lines.all().delete()
        invoice.adjustments.all().delete()
        invoice.company = company
        invoice.branch = branch
        invoice.invoice_date = invoice_date
        invoice.examination_fee = examination_fee
        invoice.notes = notes
        invoice.package = package
        invoice.status = VisitInvoice.Status.DRAFT
        invoice.journal_entry = None
        invoice.patient_share = Decimal("0")
        invoice.insurance_share = Decimal("0")
        invoice.insurance_coverage_pct = Decimal("0")
        invoice.adjustments_total = Decimal("0")
        invoice.tax_total = Decimal("0")
        invoice.total_amount = Decimal("0")
        invoice.save()
    else:
        invoice = VisitInvoice.objects.create(
            company=company,
            branch=branch,
            visit=visit,
            # بلا رقم: الرقم يُمنح عند الترحيل (post_visit_invoice).
            invoice_date=invoice_date,
            examination_fee=examination_fee,
            package=package,
            notes=notes,
            created_by=user,
        )
    # نسبة التغطية تُلتقط على كل بند وقت الإنشاء (M-080): بند قديم بلا
    # نسبة يرجع لنسبة المريض عند الترحيل.
    patient_pct = visit.patient.insurance_coverage_pct
    VisitInvoiceLine.objects.create(
        invoice=invoice,
        kind=VisitInvoiceLine.Kind.EXAMINATION,
        description=(f"رسوم الكشف — مغطاة بالباقة {invoice.package.number}" if invoice.package_id else "رسوم الكشف"),
        amount=examination_fee,
        insurance_coverage_pct=patient_pct,
    )
    # سياسة الفوترة: المحاسبة عند تنفيذ الفحص لا عند طلبه — تُفوتر
    # الفحوصات ذات النتيجة الجاهزة فقط؛ المطلوب ولم تظهر نتيجته بعد
    # لا يدخل الفاتورة حتى تُسجَّل نتيجته.
    for order in visit.lab_orders.filter(status=LabOrder.Status.RESULT_READY).order_by("id"):
        if order.invoice_lines.exists():
            raise ValueError("طلب فحص مفوتر بالفعل — لا فوترة مزدوجة.")
        VisitInvoiceLine.objects.create(
            invoice=invoice,
            kind=(VisitInvoiceLine.Kind.LAB if order.kind == LabOrder.Kind.LAB else VisitInvoiceLine.Kind.RADIOLOGY),
            description=f"{order.get_kind_display()} — {order.test_name}",
            amount=_money(order.price),
            lab_order=order,
            insurance_coverage_pct=patient_pct,
        )
    rx = getattr(visit, "prescription", None)
    if rx is not None:
        for line in rx.lines.filter(dispensed=True).order_by("id"):
            # سعر البيع المخزَّن وقت الصرف؛ سطر قديم بلا سعر مخزَّن
            # (صُرف قبل إضافة الحقل) يعود لسعر المنتج الحالي.
            sale_price = line.unit_sale_price if line.unit_sale_price is not None else line.product.sale_price
            price = _money(line.quantity * sale_price)
            VisitInvoiceLine.objects.create(
                invoice=invoice,
                kind=VisitInvoiceLine.Kind.MEDICINE,
                description=f"{line.medicine_name} × {line.quantity}",
                amount=price,
                prescription_line=line,
                insurance_coverage_pct=patient_pct,
            )
    apply_visit_invoice_adjustments(invoice, adjustments)
    return invoice


@transaction.atomic
@audited(
    action="update",
    resource_type="visit_invoice",
    document=VisitInvoice,
    source="invoice_id",
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    label_field="number",
)
def update_draft_invoice(invoice_id, *, company, examination_fee=None, notes=None, actor=None) -> VisitInvoice:
    """تعديل مسودة فاتورة زيارة قبل الترحيل (L-029).

    كانت المسودة غير قابلة للتعديل إطلاقًا: خطأ في رسم الكشف أو ملاحظة
    يعني حذف الفاتورة وإعادة إصدارها. التعديل مقصور على المسودة —
    بعد الترحيل لا شيء يتغيّر إلا بالعكس.
    """
    invoice = VisitInvoice.objects.select_for_update().get(pk=invoice_id, company=company)
    if invoice.status != VisitInvoice.Status.DRAFT:
        raise ValueError("لا تُعدَّل فاتورة بعد ترحيلها — اعكسها بقيد عكسي وأصدر غيرها.")
    changed = []
    if examination_fee is not None:
        fee = _money(examination_fee)
        if fee < 0:
            raise ValueError("رسوم الكشف لا تكون سالبة.")
        invoice.examination_fee = fee
        changed.append("examination_fee")
        line = invoice.lines.filter(kind=VisitInvoiceLine.Kind.EXAMINATION).first()
        if line is not None:
            line.amount = fee
            line.save(update_fields=("amount",))
    if notes is not None:
        invoice.notes = (notes or "").strip()
        changed.append("notes")
    if not changed:
        raise ValueError("لا تغيير في الفاتورة — أدخل رسومًا أو ملاحظة.")
    refresh_visit_invoice_totals(invoice)
    invoice.save(
        update_fields=(*changed, "adjustments_total", "tax_total", "total_amount"),
    )
    return invoice


ADJUSTMENT_ALLOWED_KINDS = {
    # MED-M2: الحساب المقابل لبند الإضافة/الخصم محصور بنوع الحساب.
    # إضافة على المريض دخل، فحسابها إيراد (4xxx). والخصم/الحملة في العُرف
    # المحاسبي تخفيض إيراد (مدين على 4xxx) أو تكلفة نتحملها (6xxx).
    # أصول وخصوم وحقوق ملكية ممنوعة: قيد بند على 3200 يزيد حقوق الملكية
    # بدل الإيراد فلا يظهر في قائمة الدخل أصلًا.
    "ADDITION": (ChartOfAccount.Kind.REVENUE,),
    "DEDUCTION": (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE),
}


def assert_adjustment_account(kind, account, *, label=""):
    """حساب بند إضافة/خصم داخل القائمة البيضاء لنوعه — وإلا رفض صريح."""
    if account is None:
        return
    allowed = ADJUSTMENT_ALLOWED_KINDS.get(kind)
    if allowed is None:
        return
    if account.kind in allowed:
        return
    if kind == "ADDITION":
        rule = "بند الإضافة يُقيَّد على حساب إيرادات (4xxx) فقط"
    else:
        rule = "بند الخصم يُقيَّد على حساب إيراد (4xxx) أو مصروف (6xxx) فقط"
    name = f" «{label}»" if label else ""
    raise ValueError(
        f"حساب البند{name} ({account.code} — {account.name_ar}) من نوع "
        f"«{account.get_kind_display()}» — {rule}؛ أصول وخصوم وحقوق ملكية ممنوعة، "
        "لأن القيد عليها يخرج البند من قائمة الدخل إلى الميزانية."
    )


@transaction.atomic
@audited(
    action="post",
    resource_type="visit_invoice",
    document=VisitInvoice,
    source="invoice_id",
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    label_field="number",
    details=invoice_posted,
)
def post_visit_invoice(invoice_id, *, company, actor=None) -> VisitInvoice:
    """ترحيل فاتورة زيارة: مدين 1100 بحصة المريض + مدين 1120 بحصة التأمين
    / دائن 4310 بالإجمالي. نسبة التغطية من ملف المريض وقت الترحيل."""
    # قفل الزيارة أولًا (ثم الفاتورة) بنفس ترتيب بقية المسارات، فلا يمرّ
    # ترحيلٌ متزامن مع إلغاء الزيارة.
    visit_id = VisitInvoice.objects.filter(pk=invoice_id, company=company).values_list("visit_id", flat=True).first()
    if visit_id is None:
        raise VisitInvoice.DoesNotExist("فاتورة الزيارة غير موجودة.")
    visit = Visit.objects.select_for_update().get(pk=visit_id)
    invoice = (
        VisitInvoice.objects.select_for_update()
        .select_related(
            "company",
            "visit__patient",
        )
        .get(pk=invoice_id, company=company)
    )
    if invoice.status != VisitInvoice.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل فاتورة ليست مسودة.")
    # زيارة أُلغيت بعد إنشاء فاتورتها المسودة: ترحيلها كان يرحّل إيرادًا
    # لزيارة ملغاة ثم يمسح الإلغاء بحالة BILLED.
    if visit.status == Visit.Status.CANCELLED:
        raise ValueError("الزيارة ملغاة — لا تُرحَّل فاتورتها؛ أصدر زيارة جديدة بدلًا منها.")
    for adj in invoice.adjustments.select_related("item", "account").all():
        if (
            adj.item.patient_id != invoice.visit.patient_id
            or adj.account.company_id != invoice.company_id
            or not adj.account.is_active
        ):
            raise ValueError("بند إضافة/خصم لا يخص مريض الفاتورة أو حسابه تابع لشركة أخرى أو غير نشط.")
        # MED-M2: الحساب المقابل لنوع البند — إضافة على الإيراد، وخصم على
        # الإيراد أو المصروف. يغطي البنود القديمة التي سبقت الحارس.
        assert_adjustment_account(adj.kind, adj.account, label=adj.name)
    refresh_visit_invoice_totals(invoice)
    lines_total = invoice_lines_total(invoice)
    total = invoice.total_amount
    # M-075: زيارة مجانية (خصم ١٠٠٪) إجماليها صفر — كانت مرفوضة هنا،
    # والزيارة لا تُلغى ما دامت لها فاتورة مسودة، فتبقى عالقة: لا تُفوتر
    # ولا تُلغى. الصفر إجمالي صحيح (الإيراد والخصم يتقابلان في القيد)،
    # والسالب وحده مرفوض. وفاتورة بلا أي مبلغ أصلًا لا شيء يُرحَّل فيها.
    if total < 0:
        raise ValueError("إجمالي الفاتورة لا يكون سالبًا — راجع الإضافات والخصومات.")
    # بند ٥١: فاتورة زيارة مغطاة بباقة إجماليها صفر (لا رسوم كشف ولا بنود
    # إضافية) ليست فاتورة فارغة — الإيراد يُعترف به من الباقة عند الاستهلاك،
    # فتُرحَّل بلا قيد مالي ويُستهلك منها وحدة.
    if lines_total == 0 and invoice.adjustments_total == 0 and invoice.tax_total == 0 and not invoice.package_id:
        raise ValueError("الفاتورة بلا مبالغ — لا شيء يُرحَّل.")
    # الرقم والتاريخ قبل أي قيد: فاتورة مسودة بتاريخ أقدم من آخر فاتورة
    # مرحّلة تُرفض ولا تُرحَّل.
    assert_not_before_last_numbered(
        invoice.company,
        VisitInvoice,
        "invoice_date",
        invoice.invoice_date,
        label="فاتورة زيارة",
        exclude_pk=invoice.pk,
    )
    assign_number(invoice, "medical_invoice_counter", "MINV")
    patient = invoice.visit.patient
    default_pct = patient.insurance_coverage_pct or Decimal("0")
    # لقطة التأمين وقت الفاتورة (M-077): المطالبة تُقدَّم لاحقًا، وقد يتغيّر
    # تأمين المريض في الفترة بينهما.
    insurance_company = (patient.insurance_company or "").strip()
    insurance_policy_number = (patient.insurance_policy_number or "").strip()
    if default_pct < 0 or default_pct > 100:
        raise ValueError("نسبة تغطية التأمين يجب أن تكون بين 0 و 100.")
    # M-080: الحصة تُحسب لكل بند بنسبته هو، لا بنسبة واحدة على الإجمالي.
    # بند بلا نسبة (فاتورة قديمة) يرجع لنسبة المريض.
    lines_total_for_pct = invoice_lines_total(invoice)
    insurance_on_lines = Decimal("0")
    for line in invoice.lines.all():
        line_pct = line.insurance_coverage_pct
        line_pct = default_pct if line_pct is None else line_pct
        if line_pct < 0 or line_pct > 100:
            raise ValueError("نسبة تغطية التأمين على البند يجب أن تكون بين 0 و 100.")
        insurance_on_lines += _money(Decimal(str(line.amount)) * line_pct / Decimal("100"))
    # الإضافات والخصومات على مستوى الفاتورة تُوزَّع بنسبة التغطية المرجّحة
    # للبنود (لا بنسبة المريض وحدها)، فيبقى سلوك الفواتير أحادية النسبة كما
    # كان: الإجمالي × النسبة.
    blended = (
        _money(insurance_on_lines * Decimal("100") / lines_total_for_pct) if lines_total_for_pct > 0 else default_pct
    )
    insurance_share = _money(
        insurance_on_lines + _money((invoice.adjustments_total + invoice.tax_total) * blended / Decimal("100"))
    )
    patient_share = _money(total - insurance_share)
    # نسبة مجمّعة للعرض فقط (الحصة على الإجمالي).
    pct = _money(insurance_share * Decimal("100") / total) if total > 0 else Decimal("0")
    accounts = _accounts(invoice.company)
    # بند ٤٧: مبالغ الفاتورة بعملة الوثيقة، والقيد بالأساسي بسعر صرفها.
    # كل سطر يُحوَّل بسعر الفاتورة نفسه، والحصتان تُقسمان على الإجمالي
    # المحوَّل نفسه (لا حاصل ضرب كل حصة) فلا يبقى فرق قرش بين المدين
    # والدائن. فاتورة بعملة الشركة سعرها 1 فتحويلها لا يغيّر رقمًا.
    to_base = invoice.to_base
    lines = [
        {"account": accounts["revenue"], "debit": Decimal("0"), "credit": to_base(lines_total)},
    ]
    for adj in invoice.adjustments.select_related("account").all():
        if adj.amount <= 0:
            continue
        if adj.kind == MedicalInvoiceAdjustmentItem.Kind.ADDITION:
            lines.append({"account": adj.account, "debit": Decimal("0"), "credit": to_base(adj.amount)})
        else:
            lines.append({"account": adj.account, "debit": to_base(adj.amount), "credit": Decimal("0")})
    if invoice.tax_total != 0:
        base_tax = to_base(invoice.tax_total)
        lines.append(
            {
                "account": accounts["tax"],
                "debit": -base_tax if base_tax < 0 else Decimal("0"),
                "credit": base_tax if base_tax > 0 else Decimal("0"),
            }
        )
    base_total = _money(
        sum((line["credit"] for line in lines), Decimal("0")) - sum((line["debit"] for line in lines), Decimal("0"))
    )
    base_patient_share = to_base(patient_share)
    base_insurance_share = _money(base_total - base_patient_share)
    if patient_share > 0:
        lines.insert(0, {"account": accounts["receivable"], "debit": base_patient_share, "credit": Decimal("0")})
    if insurance_share > 0:
        lines.insert(
            0 if patient_share <= 0 else 1,
            {
                "account": accounts["insurance_receivable"],
                "debit": base_insurance_share,
                "credit": Decimal("0"),
            },
        )
    # قيد بكل سطوره صفر لا معنى له (فاتورة مغطاة بالباقة): يُترك بلا قيد
    # والإيراد يُعترف به في قيد استهلاك الباقة.
    entry = None
    if any(_money(line["debit"]) != 0 or _money(line["credit"]) != 0 for line in lines):
        entry = post_journal(
            company=invoice.company,
            entry_date=invoice.invoice_date,
            description=f"فاتورة زيارة {invoice.number} — {patient.name}",
            lines=lines,
            source_type="visit_invoice",
            source_id=invoice.pk,
            created_by=actor,
            branch=invoice.branch,
        )
    invoice.total_amount = total  # adjustments/tax totals refreshed above
    invoice.patient_share = patient_share
    invoice.insurance_share = insurance_share
    invoice.insurance_coverage_pct = pct
    invoice.insurance_company = insurance_company
    invoice.insurance_policy_number = insurance_policy_number
    invoice.journal_entry = entry
    invoice.status = VisitInvoice.Status.POSTED
    invoice.save(
        update_fields=(
            "number",
            "adjustments_total",
            "tax_total",
            "total_amount",
            "patient_share",
            "insurance_share",
            "insurance_coverage_pct",
            "insurance_company",
            "insurance_policy_number",
            "journal_entry",
            "status",
        )
    )
    visit = invoice.visit
    visit.status = Visit.Status.BILLED
    visit.save(update_fields=("status",))
    # بند ٥١: باقة مغطية — تُستهلك وحدة واحدة وتُعترف بإيرادها الآن (لحظة
    # تقديم الخدمة)، لأن رسوم الكشف لم تُحاسب على الفاتورة.
    if invoice.package_id:
        consume_patient_package(
            invoice.package,
            visit=visit,
            invoice=invoice,
            day=invoice.invoice_date,
            actor=actor,
        )
    # بند ٥١: سلف المريض تُخصم تلقائيًا على مستحق الفاتورة (الأقدم أولًا) —
    # نفس سياسة سلف العملاء في retail.
    consume_patient_advances_on_invoice(invoice, user=actor)
    # M-076: إعادة إصدار فاتورة بعد شطب الدواء — الإيراد عاد، فتعود تكلفة
    # الدواء إلى 5000 (تكلفة المبيعات) بعكس قيد الشطب؛ تركها في 5700 كان
    # يخلق إيرادًا بلا تكلفة وشطبًا لم يبقَ له معنى.
    _restore_medicine_writeoff(invoice, actor=actor, entry_date=invoice.invoice_date)
    return invoice


def _restore_medicine_writeoff(invoice, *, actor=None, entry_date=None) -> None:
    """عكس قيود شطب أدوية الزيارة القائمة عند إعادة فوترة الدواء (M-076)."""
    if not invoice.lines.filter(kind=VisitInvoiceLine.Kind.MEDICINE).exists():
        return
    entries = JournalEntry.objects.filter(
        company=invoice.company,
        source_type=MEDICINE_WRITEOFF_SOURCE,
        source_id=str(invoice.visit_id),
        status=JournalEntry.Status.POSTED,
    )
    for entry in entries:
        reverse_journal(
            entry,
            created_by=actor,
            entry_date=max(entry_date or clock_today(), entry.entry_date),
            _document_reversal=True,
        )
        log_action(
            user=actor,
            company=invoice.company,
            action="medicine_writeoff_restored",
            resource_type="visit_invoice",
            object_id=invoice.pk,
            label=f"إعادة فوترة دواء مشطوب — فاتورة {invoice.number or invoice.pk}",
            details={"writeoff_entry": entry.number},
        )


@transaction.atomic
def reverse_visit_invoice(
    invoice_id,
    *,
    company,
    actor=None,
    write_off_dispensed_medicine=False,
    write_off_reason="",
) -> VisitInvoice:
    """عكس فاتورة زيارة — مرفوض بعد تقديم مطالبة تأمين أو بعد أي تحصيل.
    الأدوية المصروفة لا تعود للمخزون (صُرفت للمريض فعلًا).

    الدواء المصروف (MD-01): عكس الفاتورة وحده يُسقط الإيراد ويُبقي تكلفة
    الدواء في 5000 كخسارة بلا تفسير — وهو عكس صامت ممنوع. فالعكس بعد
    الصرف مرفوض إلا بمسار شطب صريح: ``write_off_dispensed_medicine=True``
    مع سبب مكتوب في ``write_off_reason``، فيُنقل رصيد تكلفة الأدوية
    المصروفة من 5000 إلى حساب «شطب أدوية مصروفة» 5700 بقيد مستقل
    بيانه يحمل السبب، ويُسجَّل السبب نفسه في سجل التدقيق. شطب واحد لكل
    زيارة: تكلفة الدواء نفسها لا تُشطب مرتين. المسار الصريح يشترط سببًا
    مكتوبًا، والمسار الآلي (عكس بعد الصرف دون طلب شطب) يولّد سببًا واضحًا.

    قيد العكس بتاريخ تنفيذ العكس الفعلي لا تاريخ الفاتورة: فاتورة
    ديسمبر المعكوسة في يناير بعد إقفال ديسمبر تُعكس في يناير، فتبقى
    أرصدة ديسمبر التاريخية (مريض/تأمين/إيراد) كما كانت وتتصفّر
    الأرصدة التراكمية من تاريخ العكس.
    """
    invoice = (
        VisitInvoice.objects.select_for_update()
        .select_related(
            "company",
            "visit",
        )
        .get(pk=invoice_id, company=company)
    )
    if invoice.status != VisitInvoice.Status.POSTED:
        raise ValueError("لا يوجد فاتورة مرحّلة لعكسها.")
    if hasattr(invoice, "insurance_claim") and invoice.insurance_claim.status != InsuranceClaim.Status.DRAFT:
        raise ValueError("الفاتورة عليها مطالبة تأمين مقدَّمة — لا يمكن عكسها.")
    if invoice.payments.filter(status=VisitPayment.Status.POSTED).exists():
        raise ValueError("الفاتورة عليها تحصيلات — اعكسها أولًا.")
    # بند ٥١: تخصيص سلفة سدادٌ مسجَّل بقيده — عكس الفاتورة تحته يترك
    # الالتزام 2145 مسحوبًا على فاتورة غير قائمة.
    if invoice.advance_allocations.filter(reversed=False).exists():
        raise ValueError("الفاتورة عليها تخصيصات سلف — اعكس التخصيصات أولًا ثم اعكس الفاتورة.")
    if invoice.journal_entry is None and not invoice.package_id:
        raise ValueError("الفاتورة بلا قيد مرحّل.")
    visit = invoice.visit
    dispensed_lines = list(PrescriptionLine.objects.filter(prescription__visit=visit, dispensed=True))
    reason = (write_off_reason or "").strip()
    if dispensed_lines and not write_off_dispensed_medicine:
        # MD-01: العكس بعد صرف الدواء لا يُمنع — يصبح إشعار دائن: الدواء يبقى
        # مصرفًا والخسارة تظهر بقيد شطب صريح على 5700 بدل أن تبقى في 5000
        # بلا تفسير. السبب يُطلب كتابةً أو يُولّد وصفًا واضحًا للقيد.
        write_off_dispensed_medicine = True
        reason = reason or (
            f"عكس فاتورة زيارة {invoice.number} بعد صرف الدواء — إشعار دائن وشطب صريح لتكلفة الدواء المصروف"
        )
    accounts = _accounts(invoice.company)
    dispensed_cost = Decimal("0")
    if write_off_dispensed_medicine:
        if not dispensed_lines:
            raise ValueError("لا أدوية مصروفة على هذه الزيارة — لا شيء يُشطب.")
        # تكلفة الدواء المصروف تُشطب مرة واحدة فقط لكل زيارة: الزيارة التي
        # أُعيدت فوترتها ثم عُكست ثانية يكون دواؤها مشطوبًا سلفًا، فيُعكس
        # قيد الفاتورة وحده بلا شطب ثانٍ لنفس التكلفة — لا يُرفض العكس.
        total_dispensed_cost = sum((line.total_cost or Decimal("0") for line in dispensed_lines), Decimal("0"))
        # المتبقي المشطوب = مدين − دائن على 5700 لهذه الزيارة: إعادة الفوترة
        # تعكس الشطب (M-076)، فيعود المتبقي صفرًا ويُشطب من جديد عند عكس
        # ثالث بدل أن يُحسب الشطب القديم شطبًا قائمًا.
        writeoff_totals = JournalLine.objects.filter(
            entry__company=invoice.company,
            entry__source_type=MEDICINE_WRITEOFF_SOURCE,
            entry__source_id=str(visit.pk),
            account=accounts["medicine_writeoff"],
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        already_written_off = _money(
            (writeoff_totals["debit"] or Decimal("0")) - (writeoff_totals["credit"] or Decimal("0"))
        )
        if already_written_off < 0:
            already_written_off = Decimal("0")
        dispensed_cost = _money(total_dispensed_cost - already_written_off)
        if dispensed_cost < 0:
            dispensed_cost = Decimal("0")
        if dispensed_cost > 0 and not reason:
            # الشطب الصريح يحتاج سببًا مكتوبًا: السبب التلقائي مقصور على
            # المسار الآلي (عكس بعد الصرف) حتى لا يُشطب بلا تفسير.
            raise ValueError("شطب الأدوية المصروفة يحتاج سببًا مكتوبًا في write_off_reason — الشطب بلا تفسير ممنوع.")
    reversal_date = (
        max(clock_today(), invoice.journal_entry.entry_date) if invoice.journal_entry is not None else clock_today()
    )
    if invoice.journal_entry is not None:
        reverse_journal(invoice.journal_entry, created_by=actor, entry_date=reversal_date)
    if write_off_dispensed_medicine and dispensed_cost > 0:
        # الشطب يعكس تكلفة الصرف من حساب تكلفة صنفها نفسه (لا 5000 الجذر):
        # المتبقي المشطوب يُوزَّع على تكلفة السطور بنسبتها، فيُقيَّد كل دواء
        # على حسابه، ويبقى إجمالي الشطب كما هو بالقرش.
        writeoff_entries = [(line.product, line.total_cost or Decimal("0")) for line in dispensed_lines]
        shares = distribute_total([amount for _product, amount in writeoff_entries], dispensed_cost)
        resolver = ProductAccountResolver(invoice.company)
        writeoff_entry = post_journal(
            company=invoice.company,
            entry_date=reversal_date,
            description=f"شطب أدوية مصروفة — زيارة {visit.number} — {reason}",
            lines=[
                {
                    "account": accounts["medicine_writeoff"],
                    "debit": dispensed_cost,
                    "credit": Decimal("0"),
                },
                *resolver.lines(
                    [(product, share) for (product, _amount), share in zip(writeoff_entries, shares)],
                    field="cogs_account",
                    side="credit",
                    branch=visit.branch,
                ),
            ],
            source_type=MEDICINE_WRITEOFF_SOURCE,
            source_id=str(visit.pk),
            created_by=actor,
            branch=visit.branch,
        )
        log_action(
            user=actor,
            company=invoice.company,
            action="medicine_writeoff",
            resource_type="visit_invoice",
            object_id=invoice.pk,
            label=f"شطب أدوية مصروفة — فاتورة {invoice.number}",
            details={
                "reason": reason,
                "amount": str(dispensed_cost),
                "account": accounts["medicine_writeoff"].code,
                "entry": writeoff_entry.pk if writeoff_entry is not None else None,
                "visit": visit.number,
            },
        )
    invoice.status = VisitInvoice.Status.REVERSED
    invoice.save(update_fields=("status",))
    visit.status = Visit.Status.OPEN
    visit.save(update_fields=("status",))
    # بند ٥١: عكس الفاتورة يعيد وحدة الباقة إلى رصيد المريض والالتزام إلى
    # 2145 — وإلا بقيت الوحدة مستهلكة على زيارة أُلغيت فاتورتها.
    consumption = PatientPackageConsumption.objects.filter(invoice=invoice, reversed=False).first()
    if consumption is not None:
        reverse_patient_package_consumption(
            consumption,
            actor=actor,
            entry_date=reversal_date,
            reason=f"عكس فاتورة زيارة {invoice.number}",
        )
    return invoice


# ---------------------------------------------------------------------------
# التحصيل
# ---------------------------------------------------------------------------


def _cheque_settled(invoice, kind):
    """ما سدّده شيك وارد مرتبط بالفاتورة (بند ٢ و٣).

    الشيك الوارد الطبي يُسجَّل على فاتورة الزيارة، وقيد استلامه (أو تحصيله
    الفوري) يخفض ذمة الطرف في الدفاتر. قبل هذا الربط كان المستحق يُحسب من
    `VisitPayment` وحدها، فيبقى كاملًا رغم الشيك ويُقبل تحصيل نقدي ثانٍ —
    تحصيل مزدوج صامت (24,000 في تقرير السيناريو).
    """
    from cheques.models import Cheque

    cheques = Cheque.objects.filter(
        company_id=invoice.company_id,
        kind=Cheque.Kind.RECEIVED,
        medical_invoice_id=invoice.pk,
        party_type=Cheque.PartyType.PATIENT if kind == VisitPayment.Kind.PATIENT else Cheque.PartyType.INSURANCE,
    ).exclude(status=Cheque.Status.CANCELLED)
    total = Decimal("0")
    for cheque in cheques:
        if cheque.status == Cheque.Status.BOUNCED and cheque.reversal_entry_id is None:
            # مرتد ولم يُعَد تقديمه: ذمته عادت، فلا يُحسب سدادًا.
            continue
        total += cheque.amount
    return _money(total)


def _invoice_base_rate(invoice) -> Decimal:
    """سعر تحويل مبالغ الفاتورة إلى العملة الأساسية (١ للفاتورة المحلية)."""
    if not invoice.currency_id or invoice.currency_id == invoice.company.currency_id:
        return Decimal("1")
    rate = Decimal(str(invoice.exchange_rate or 0))
    return rate if rate > 0 else Decimal("1")


def _advance_settled_in_invoice_currency(invoice) -> Decimal:
    """إجمالي تخصيصات السلف على الفاتورة بوحدة عملة الفاتورة.

    الفاتورة الأجنبية: `settled_fc` هو المسدد بعملة الفاتورة، و`amount`
    بالأساسي. الخلط بين الوحدتين كان يخصم 7,500 جنيه من مستحق 150 دولار،
    فيطلع المستحق سالبًا بعد تخصيص كامل.
    """
    total = Decimal("0")
    foreign = invoice.currency_id and invoice.currency_id != invoice.company.currency_id
    rate = _invoice_base_rate(invoice)
    for row in invoice.advance_allocations.filter(reversed=False):
        if foreign:
            settled_fc = row.settled_fc
            if settled_fc is None:
                settled_fc = (Decimal(str(row.amount or 0)) / rate).quantize(CENT, rounding=ROUND_HALF_UP)
            total += Decimal(str(settled_fc))
        else:
            total += Decimal(str(row.amount or 0))
    return total


def patient_outstanding(invoice: VisitInvoice) -> Decimal:
    """متبقي حصة المريض = الحصة − التحصيلات النقدية − شيكات المريض − تخصيصات السلف.

    الشيك الوارد على الفاتورة سدادٌ كامل بمجرد استلامه (قيد 1120/1100 كما
    في مسار العملاء)، فخصمه هنا يمنع تحصيلًا ثانيًا لنفس الحصة. وتخصيص
    السلفة (مدين 2145 / دائن 1100) سدادٌ كذلك، فلا يبقى مستحق بعد أن
    خُصمت السلفة عليه."""
    paid = invoice.payments.filter(
        kind=VisitPayment.Kind.PATIENT,
        status=VisitPayment.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # تخصيصات السلف بوحدة عملة الفاتورة: الأجنبية بـ settled_fc لا بالمبلغ
    # الأساسي (وإلا خُصم جنيه من دولار).
    allocated = _advance_settled_in_invoice_currency(invoice)
    return _money(invoice.patient_share - paid - allocated - _cheque_settled(invoice, VisitPayment.Kind.PATIENT))


def insurance_outstanding(invoice: VisitInvoice) -> Decimal:
    """المستحق على التأمين = المعتمَد من المطالبة − المحصَّل من التأمين."""
    claim = getattr(invoice, "insurance_claim", None)
    if claim is None or claim.approved_amount is None:
        return Decimal("0")
    paid = invoice.payments.filter(
        kind=VisitPayment.Kind.INSURANCE,
        status=VisitPayment.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # شيك شركة التأمين المرتبط بالفاتورة يسدد المطالبة المعتمدة (بند ٣).
    return _money(claim.approved_amount - paid - _cheque_settled(invoice, VisitPayment.Kind.INSURANCE))


@transaction.atomic
@audited(
    action="create",
    resource_type="visit_payment",
    document=VisitInvoice,
    source="invoice",
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    log_document="result",
    result_fields=VISIT_PAYMENT_AUDIT_FIELDS,
    label=payment_label,
    details=payment_created,
)
def collect_visit_payment(
    *,
    company,
    branch,
    invoice,
    treasury_account,
    payment_date,
    amount,
    kind,
    notes="",
    user=None,
    exchange_rate=None,
) -> VisitPayment:
    """تحصيل من فاتورة زيارة عبر الخزينة — مرفوض عند تجاوز المستحق.

    تحصيل التأمين يشترط مطالبة معتمَدة (كليًا أو جزئيًا) ويُقاس على
    المبلغ المعتمَد لا على حصة التأمين الأصلية."""
    amount = _money(amount)
    invoice = VisitInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status != VisitInvoice.Status.POSTED:
        raise ValueError("لا يمكن التحصيل من فاتورة غير مرحّلة.")
    # سلامة الفرع/الشركة: التحصيل يتبع فرع الفاتورة وشركتها، والخزينة
    # من الشركة نفسها (ومن الفرع نفسه إن كانت مربوطة بفرع).
    if company.pk != invoice.company_id:
        raise ValueError("شركة التحصيل لا تطابق شركة الفاتورة.")
    if branch is None or branch.company_id != invoice.company_id:
        raise ValueError("فرع التحصيل لا ينتمي إلى شركة الفاتورة.")
    if branch.pk != invoice.branch_id:
        raise ValueError("فرع التحصيل لا يطابق فرع الفاتورة.")
    if treasury_account.company_id != invoice.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى شركة الفاتورة.")
    if treasury_account.branch_id is not None and treasury_account.branch_id != invoice.branch_id:
        raise ValueError("فرع حساب الخزينة لا يطابق فرع الفاتورة — اختر خزينة من نفس الفرع.")
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # تاريخ التحصيل: لا مستقبلًا (نقد لم يُقبض بعد يُسجَّل في الخزينة
    # والدفتر قبل حدوثه) ولا قبل تاريخ الفاتورة (تحصيل يسبق الاستحقاق).
    if isinstance(payment_date, datetime.datetime):
        payment_date = payment_date.date()
    elif isinstance(payment_date, str):
        payment_date = datetime.date.fromisoformat(payment_date)
    if payment_date is None:
        raise ValueError("تاريخ التحصيل مطلوب.")
    today = clock_today()
    if payment_date > today:
        raise ValueError(f"تاريخ التحصيل ({payment_date}) في المستقبل — لا يُسجَّل قبض لم يحدث بعد.")
    if invoice.invoice_date and payment_date < invoice.invoice_date:
        raise ValueError(
            f"تاريخ التحصيل ({payment_date}) قبل تاريخ الفاتورة ({invoice.invoice_date}) — لا يُقبض مبلغ قبل استحقاقه."
        )
    if kind == VisitPayment.Kind.PATIENT:
        outstanding = patient_outstanding(invoice)
        counterpart = customer_control_account(company)
    elif kind == VisitPayment.Kind.INSURANCE:
        claim = getattr(invoice, "insurance_claim", None)
        if claim is None or claim.status not in (
            InsuranceClaim.Status.APPROVED,
            InsuranceClaim.Status.PARTIALLY_APPROVED,
        ):
            raise ValueError("لا يمكن تحصيل التأمين بلا مطالبة معتمَدة (كليًا أو جزئيًا).")
        outstanding = insurance_outstanding(invoice)
        counterpart = insurance_receivable_account(company)
    else:
        raise ValueError("نوع التحصيل غير صحيح.")
    if amount > outstanding:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المستحق ({outstanding}).")
    # سقف إجمالي الفاتورة: تحصيلات المريض والتأمين معًا لا تتجاوز
    # إجماليها أبدًا (مثال: المريض دفع 550 كاملة بعد رفض المطالبة ثم
    # أُعيد تقديمها واعتُمدت — تحصيل التأمين 385 فوقها = 935 على
    # فاتورة 550). الزيادة المدفوعة تُردّ بعكس تحصيلها أولًا.
    total_paid = invoice.payments.filter(status=VisitPayment.Status.POSTED).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    if _money(total_paid + amount) > _money(invoice.total_amount):
        raise ValueError(
            f"إجمالي التحصيلات ({_money(total_paid + amount)}) يتجاوز إجمالي الفاتورة "
            f"({_money(invoice.total_amount)}) — اعكس تحصيل الزيادة أولًا."
        )
    # بند ٤٧: المبلغ بعملة الفاتورة (هو ما يُقاصّ من حصة المريض/التأمين)،
    # والخزينة تُقيَّد بالأساسي بسعر يوم التحصيل. الذمة 1100/1120 سُجّلت
    # بسعر الفاتورة، فالفرق بين السعرين فرق صرف محقق على 4710/5710 — لا
    # إيراد ولا زيادة في الذمة: لو خُصم من الذمة ما دخل الخزينة لبقيت ذمة
    # المريض مفتوحة بمقدار الفرق وهو سدّد بالكامل.
    rate = invoice.base_exchange_rate if exchange_rate in (None, "") else _money(exchange_rate)
    if rate <= 0:
        raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
    base_amount = _money(Decimal(str(amount)) * rate)
    receivable_base = invoice.to_base(amount)
    fx_diff = _money(base_amount - receivable_base)
    receipt_kwargs = {
        "company": company,
        "treasury_account": treasury_account,
        "kind": "RECEIPT",
        "amount": base_amount,
        "transaction_date": payment_date,
        "description": f"تحصيل فاتورة زيارة {invoice.number} ({'مريض' if kind == VisitPayment.Kind.PATIENT else 'تأمين'})",
        "created_by": user,
        # فرع المستند: خزينة عامة بلا فرع كانت تُرحّل قيد التحصيل بلا
        # فرع، فيغيب التحصيل عن ميزان فرع الفاتورة ويظهر في الشركة وحدها.
        "branch": branch,
    }
    if fx_diff == 0:
        receipt_kwargs["counterpart_account"] = counterpart
    else:
        counterpart_lines = [{"account": counterpart, "debit": Decimal("0"), "credit": receivable_base}]
        if fx_diff > 0:
            counterpart_lines.append(
                {
                    "account": linked_account(company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": fx_diff,
                }
            )
        else:
            counterpart_lines.append(
                {
                    "account": linked_account(company, "realized_fx_loss_account"),
                    "debit": -fx_diff,
                    "credit": Decimal("0"),
                }
            )
        receipt_kwargs["counterpart_lines"] = counterpart_lines
    txn = post_treasury_transaction(**receipt_kwargs)
    return VisitPayment.objects.create(
        company=company,
        branch=branch,
        invoice=invoice,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        kind=kind,
        payment_date=payment_date,
        amount=amount,
        exchange_rate=rate,
        base_amount=base_amount,
        notes=notes,
        created_by=user,
    )


def _payment_fx_lines(payment, counterpart_code):
    """أسطر الطرف المقابل لعكس تحصيل فيه فرق صرف، أو None لبلا فرق.

    تُبنى من مبلغ التحصيل وسعر يومه: الذمة تُعاد بسعر الفاتورة (ما سُجّلت
    به)، والفرق يعود إلى 4710/5710 بالعكس، فلا يبقى على الذمة رصيد.
    """
    if payment.base_amount is None or payment.exchange_rate is None:
        return None
    invoice = payment.invoice
    receivable_base = invoice.to_base(payment.amount)
    fx_diff = _money(Decimal(str(payment.base_amount)) - receivable_base)
    if fx_diff == 0:
        return None
    lines = [
        {
            "account": get_or_create_account(payment.company, counterpart_code),
            "debit": Decimal("0"),
            "credit": receivable_base,
        }
    ]
    if fx_diff > 0:
        lines.append(
            {
                "account": linked_account(payment.company, "realized_fx_gain_account"),
                "debit": fx_diff,
                "credit": Decimal("0"),
            }
        )
    else:
        lines.append(
            {
                "account": linked_account(payment.company, "realized_fx_loss_account"),
                "debit": Decimal("0"),
                "credit": -fx_diff,
            }
        )
    return lines


@transaction.atomic
def reverse_visit_payment(payment_id, *, company, actor=None) -> VisitPayment:
    """عكس تحصيل زيارة: حركة خزينة عكسية (صرف) — مرفوضة عند عدم كفاية
    رصيد الخزينة.

    تاريخ العكس هو تاريخ تنفيذه الفعلي لا تاريخ التحصيل الأصلي:
    تحصيل ديسمبر المعكوس في يناير بعد إقفال ديسمبر يُسجَّل في يناير،
    ويبقى تاريخ التحصيل الأصلي محفوظًا على مستند التحصيل نفسه.
    """
    payment = (
        VisitPayment.objects.select_for_update()
        .select_related(
            "company",
            "invoice",
            "treasury_account",
        )
        .get(pk=payment_id, company=company)
    )
    if payment.status != VisitPayment.Status.POSTED:
        raise ValueError("لا يوجد تحصيل مرحّل لعكسه.")
    txn = payment.treasury_transaction
    if txn is None or txn.journal_entry.status != "POSTED":
        raise ValueError("التحصيل مرتبط بقيد غير مرحّل؛ راجع المستندات.")
    counterpart_code = (
        customer_control_account(payment.company).code if payment.kind == VisitPayment.Kind.PATIENT else "1120"
    )
    counter = post_treasury_transaction(
        company=payment.company,
        treasury_account=payment.treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        # بند ٤٧: الخزينة خرجت بالأساسي (base_amount) لا بعملة الفاتورة،
        # فالعكس يردّ نفس المبلغ الأساسي. والذمة تُعاد بنفس أسطر التحصيل
        # الأصلية معكوسة (بما فيها سطر فرق الصرف) فلا تبقى ذمة بمقدار
        # الفرق ولا يبقى فرق صرف معلقًا بعد إلغاء التحصيل.
        amount=payment.base_amount if payment.base_amount is not None else payment.amount,
        transaction_date=max(clock_today(), payment.payment_date),
        description=f"عكس تحصيل زيارة {payment.invoice.number}",
        **(
            {"counterpart_account": get_or_create_account(payment.company, counterpart_code)}
            if _payment_fx_lines(payment, counterpart_code) is None
            else {"counterpart_lines": _payment_fx_lines(payment, counterpart_code)}
        ),
        created_by=actor,
        # نفس قاعدة التحصيل: قيد العكس يتبع فرع التحصيل لا فرع الخزينة
        # (الخزينة العامة بلا فرع كانت تُخرج قيد العكس بلا فرع).
        branch=payment.branch,
    )
    payment.reversal_transaction = counter
    payment.status = VisitPayment.Status.REVERSED
    payment.save(update_fields=("reversal_transaction", "status"))
    if payment.kind == VisitPayment.Kind.INSURANCE:
        # عكس تحصيل التأمين بعد تسوية المطالبة يعيد فتحها: المستحق
        # التأميني عاد قائمًا، فبقاؤها SETTLED يكذّب الحالة. تعود
        # لحالة قرارها (اعتماد كلي/جزئي) ويُلغى تاريخ التسوية،
        # مع سجل تدقيق بإعادة الفتح وسببها.
        claim = InsuranceClaim.objects.select_for_update().filter(invoice_id=payment.invoice_id).first()
        if claim is not None and claim.status == InsuranceClaim.Status.SETTLED:
            reopened = (
                InsuranceClaim.Status.APPROVED
                if (claim.approved_amount or Decimal("0")) >= claim.claimed_amount
                else InsuranceClaim.Status.PARTIALLY_APPROVED
            )
            claim.status = reopened
            claim.settlement_date = None
            claim.save(update_fields=("status", "settlement_date"))
            log_action(
                user=actor,
                company=payment.company,
                action="update",
                resource_type="insurance_claim",
                object_id=claim.pk,
                label=f"إعادة فتح مطالبة التأمين {claim.number} بعد عكس تحصيلها",
                details={
                    "status_from": InsuranceClaim.Status.SETTLED,
                    "status_to": reopened,
                    "reversed_payment_id": payment.pk,
                    "amount": str(payment.amount),
                },
            )
    return payment


# ---------------------------------------------------------------------------
# مطالبات التأمين
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="create",
    resource_type="insurance_opening_receivable",
    document=InsuranceOpeningReceivable,
    fields=INSURANCE_OPENING_AUDIT_FIELDS,
    log_document="result",
    label_field="insurance_company",
)
def create_insurance_opening_receivable(
    *,
    company,
    branch,
    patient,
    insurance_company,
    amount,
    as_of_date,
    policy_number="",
    notes="",
    actor=None,
):
    """ذمة تأمين افتتاحية مربوطة بمريض (MED-M5) — مدين 1120 / دائن 3100.

    القيد الافتتاحي العام يرفض 1120 (حساب رقابي)، فرصيد سابق على شركات
    التأمين لا مكان له إلا هنا: الوثيقة تسمّي المريض وشركة التأمين
    والمبلغ وتاريخ الرصيد، فتبقى الذمة قابلة للتحصيل والتسوية بدل أن
    تكون رقمًا بلا صاحب.
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الذمة الافتتاحية يجب أن يكون أكبر من صفر.")
    insurance_company = (insurance_company or "").strip()
    if not insurance_company:
        raise ValueError("شركة التأمين مطلوبة — الذمة بلا شركة تأمين لا تُحصَّل.")
    if patient is None or patient.company_id != company.pk:
        raise ValueError("المريض لا ينتمي إلى شركة الذمة.")
    if branch is None or branch.company_id != company.pk:
        raise ValueError("فرع الذمة لا ينتمي إلى الشركة.")
    as_of_date = _claim_event_date(as_of_date, "تاريخ رصيد الذمة")
    # N2 (دفعة ٣): منع التكرار بلا اشتراط نفس التاريخ — نفس الذمة
    # بتاريخ ١/١ ثم ٢/١ كانت تُقبل فتُضاعف 1120 و3100. ذمة ثانية
    # مختلفة المبلغ لنفس المريض/الشركة تبقى ممكنة (وثيقة أخرى).
    if InsuranceOpeningReceivable.objects.filter(
        company=company,
        patient=patient,
        insurance_company=insurance_company,
        amount=amount,
        status__in=(
            InsuranceOpeningReceivable.Status.POSTED,
            InsuranceOpeningReceivable.Status.PARTIALLY_COLLECTED,
            InsuranceOpeningReceivable.Status.SETTLED,
        ),
    ).exists():
        raise ValueError(
            f"يوجد رصيد افتتاحي مسجَّل بالفعل للمريض {patient.name} مع «{insurance_company}» "
            f"بمبلغ {amount} — اعكس القديم أولًا إن كان خطأً أو مكررًا بتاريخ مختلف."
        )
    row = InsuranceOpeningReceivable.objects.create(
        company=company,
        branch=branch,
        patient=patient,
        insurance_company=insurance_company,
        policy_number=(policy_number or "").strip(),
        amount=amount,
        as_of_date=as_of_date,
        notes=(notes or "").strip(),
        created_by=actor,
    )
    accounts = _accounts(company)
    row.journal_entry = post_journal(
        company=company,
        entry_date=as_of_date,
        description=f"رصيد افتتاحي — ذمة تأمين {insurance_company} على المريض {patient.name}",
        lines=[
            {"account": accounts["insurance_receivable"], "debit": amount, "credit": Decimal("0")},
            {"account": get_or_create_account(company, "3100"), "debit": Decimal("0"), "credit": amount},
        ],
        source_type="medical_insurance_opening",
        source_id=row.pk,
        created_by=actor,
        branch=branch,
    )
    row.save(update_fields=("journal_entry",))
    return row


@transaction.atomic
@audited(
    action="reverse",
    resource_type="insurance_opening_receivable",
    document=InsuranceOpeningReceivable,
    source="row_id",
    fields=INSURANCE_OPENING_AUDIT_FIELDS,
    label_field="insurance_company",
)
def reverse_insurance_opening_receivable(row_id, *, company, actor=None, reason):
    """عكس ذمة تأمين افتتاحية — قيد عكسي وسبب إلزامي."""
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValueError("سبب عكس الذمة الافتتاحية مطلوب (5 أحرف على الأقل).")
    row = InsuranceOpeningReceivable.objects.select_for_update().get(pk=row_id, company=company)
    if row.status == InsuranceOpeningReceivable.Status.REVERSED:
        raise ValueError("الذمة معكوسة بالفعل.")
    if row.collected_amount > 0:
        raise ValueError("الذمة حُصِّل منها مبلغ — لا تُعكس بعد التحصيل؛ سوِّ المتبقي أو اعكس التحصيل أولًا.")
    if row.journal_entry_id:
        reverse_journal(row.journal_entry, created_by=actor)
    row.status = InsuranceOpeningReceivable.Status.REVERSED
    row.notes = (row.notes + f"\nعكس: {reason}").strip()
    row.save(update_fields=("status", "notes"))
    return row


@transaction.atomic
@audited(
    action="collect",
    resource_type="insurance_opening_receivable",
    document=InsuranceOpeningReceivable,
    source="row_id",
    fields=INSURANCE_OPENING_AUDIT_FIELDS,
    label_field="insurance_company",
)
def collect_insurance_opening_receivable(row_id, *, company, treasury_account, amount, payment_date=None, actor=None):
    """تحصيل ذمة تأمين افتتاحية (M5، دفعة ٣): قبض خزينة مقابل 1120.

    بسقف المتبقي من الوثيقة، وتاريخ لا يسبق تاريخ الرصيد ولا يقع في
    المستقبل، وحالة جزئية/مسوّاة بحسب المحصَّل التراكمي.
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ التحصيل يجب أن يكون أكبر من صفر.")
    row = (
        InsuranceOpeningReceivable.objects.select_for_update()
        .select_related("branch", "patient")
        .get(pk=row_id, company=company)
    )
    if row.status == InsuranceOpeningReceivable.Status.REVERSED:
        raise ValueError("الذمة معكوسة — لا تحصيل عليها.")
    if treasury_account is None or treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى شركة الذمة.")
    if treasury_account.branch_id is not None and treasury_account.branch_id != row.branch_id:
        raise ValueError("فرع حساب الخزينة لا يطابق فرع الذمة — اختر خزينة من نفس الفرع.")
    payment_date = _claim_event_date(payment_date, "تاريخ التحصيل")
    if payment_date < row.as_of_date:
        raise ValueError(f"تاريخ التحصيل ({payment_date}) قبل تاريخ رصيد الذمة ({row.as_of_date}).")
    remaining = _money(row.amount - row.collected_amount)
    if amount > remaining:
        raise ValueError(f"المبلغ ({amount}) يتجاوز متبقي الذمة الافتتاحية ({remaining}).")
    post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=payment_date,
        description=f"تحصيل ذمة تأمين افتتاحية — {row.insurance_company} / {row.patient.name}",
        counterpart_account=insurance_receivable_account(company),
        created_by=actor,
        branch=row.branch,
        # بند ٢٤: ربط التحصيل بالوثيقة بتاريخه — تقرير أعمار التأمين
        # يحتاج المحصَّل **حتى تاريخ التقرير** لا المحصَّل الحالي، وإلا
        # خصم تحصيل ديسمبر من أعمار نوفمبر.
        journal_source_type="medical_insurance_opening_collection",
        journal_source_id=str(row.pk),
    )
    row.collected_amount = _money(row.collected_amount + amount)
    row.status = (
        InsuranceOpeningReceivable.Status.SETTLED
        if row.collected_amount >= row.amount
        else InsuranceOpeningReceivable.Status.PARTIALLY_COLLECTED
    )
    row.save(update_fields=("collected_amount", "status"))
    return row


def _claim_event_date(value, label):
    """تاريخ حدث مطالبة (MED-M7): المُدخل أو اليوم، ورفض المستقبل.

    تواريخ التقديم والقرار والتسوية كانت `localdate()` دائمًا، فلا يمكن
    إدخال مطالبة قديمة بتاريخها الحقيقي ولا قيد قرارها في شهره. تُقبل
    الآن صراحةً، ويُرفض التاريخ المستقبلي لأن الحدث لم يقع بعد.
    """
    if value in (None, ""):
        return clock_today()
    if isinstance(value, datetime.datetime):
        day = value.date()
    elif isinstance(value, datetime.date):
        day = value
    elif isinstance(value, str):
        try:
            day = datetime.date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError(f"{label} غير صحيح — استخدم الصيغة YYYY-MM-DD.") from exc
    else:
        raise ValueError(f"{label} غير صحيح — استخدم الصيغة YYYY-MM-DD.")
    if day > clock_today():
        raise ValueError(f"{label} ({day}) في المستقبل — لا يُسجَّل حدث لم يقع بعد.")
    return day


@transaction.atomic
@audited(
    action="submit",
    resource_type="insurance_claim",
    document=VisitInvoice,
    source="invoice_id",
    fields=VISIT_INVOICE_AUDIT_FIELDS,
    log_document="result",
    result_fields=INSURANCE_CLAIM_AUDIT_FIELDS,
    label_field="number",
    details=claim_created,
)
def submit_insurance_claim(invoice_id, *, company, actor=None, submitted_date=None) -> InsuranceClaim:
    """تقديم مطالبة تأمين على فاتورة مرحّلة لها حصة تأمين.

    submitted_date اختياري (MED-M7): مطالبة قديمة تُقدَّم بتاريخها الحقيقي؛
    ولا يسبق تاريخ التقديم تاريخ الفاتورة (استحقاق لم يوجد بعد).
    """
    invoice = (
        VisitInvoice.objects.select_for_update()
        .select_related(
            "company",
            "visit__patient",
        )
        .get(pk=invoice_id, company=company)
    )
    if invoice.status != VisitInvoice.Status.POSTED:
        raise ValueError("لا يمكن تقديم مطالبة على فاتورة غير مرحّلة.")
    if invoice.insurance_share <= 0:
        raise ValueError("الفاتورة بلا حصة تأمين — لا مطالبة عليها.")
    if hasattr(invoice, "insurance_claim"):
        claim = invoice.insurance_claim
        if claim.status != InsuranceClaim.Status.DRAFT:
            raise ValueError("المطالبة مقدَّمة بالفعل.")
    else:
        patient = invoice.visit.patient
        claim = InsuranceClaim.objects.create(
            company=invoice.company,
            invoice=invoice,
            number=_next_number(invoice.company, "insurance_claim_counter", "CLM"),
            # لقطة الفاتورة أولًا (M-077)، وملف المريض للفواتير القديمة التي
            # سُجّلت قبل وجود اللقطة.
            insurance_company=invoice.insurance_company or patient.insurance_company,
            policy_number=invoice.insurance_policy_number or patient.insurance_policy_number,
            created_by=actor,
        )
    claim.claimed_amount = invoice.insurance_share
    claim.status = InsuranceClaim.Status.SUBMITTED
    claim.submitted_date = _claim_event_date(submitted_date, "تاريخ تقديم المطالبة")
    if invoice.invoice_date and claim.submitted_date < invoice.invoice_date:
        raise ValueError(
            f"تاريخ تقديم المطالبة ({claim.submitted_date}) قبل تاريخ الفاتورة "
            f"({invoice.invoice_date}) — لا مطالبة على استحقاق لم يوجد بعد."
        )
    claim.save(update_fields=("claimed_amount", "status", "submitted_date"))
    return claim


@transaction.atomic
@audited(
    action=claim_decision_action,
    resource_type="insurance_claim",
    document=InsuranceClaim,
    source="claim_id",
    fields=INSURANCE_CLAIM_AUDIT_FIELDS,
    label_field="number",
    details=claim_decided,
)
def decide_insurance_claim(
    claim_id, decision, approved_amount=None, notes="", *, company, actor=None, decision_date=None
) -> InsuranceClaim:
    """قرار على مطالبة مقدَّمة: اعتماد كلي / جزئي / رفض.

    الجزء المرفوض يعود ذمة على المريض بقيد إعادة تصنيف
    (مدين 1100 / دائن 1120) — لا شطب صامت. الاعتماد الكلي بلا قيد.

    بعد إعادة تقديم قد يكون المحصَّل من التأمين أكبر من الاعتماد
    الجديد (مثال: مطالبة 385 اعتُمد منها 200 وحُصِّلت، ثم بعد
    الاعتراض اعتُمد 100 فقط) — تسجيل القرار كما هو كان سيجعل
    ذمة التأمين 1120 سالبة بصمت. لذلك يُرفض قرارٌ معتمَدُه أقل
    من المحصَّل فعلًا، حتى يُعكس تحصيل الزيادة (ردّها للتأمين)
    أولًا ثم يُسجَّل القرار — لا ذمة سالبة ولا التزام ردّ يتيم
    بلا مسار تسوية.
    """
    claim = (
        InsuranceClaim.objects.select_for_update()
        .select_related(
            "company",
            "invoice",
        )
        .get(pk=claim_id, company=company)
    )
    if claim.status != InsuranceClaim.Status.SUBMITTED:
        raise ValueError("لا يمكن البت في مطالبة ليست مقدَّمة.")
    if decision not in (
        InsuranceClaim.Status.APPROVED,
        InsuranceClaim.Status.PARTIALLY_APPROVED,
        InsuranceClaim.Status.REJECTED,
    ):
        raise ValueError("القرار غير صحيح.")
    claimed = _money(claim.claimed_amount)
    if decision == InsuranceClaim.Status.APPROVED:
        approved = claimed
    elif decision == InsuranceClaim.Status.REJECTED:
        approved = Decimal("0")
    else:
        if approved_amount is None:
            raise ValueError("الاعتماد الجزئي يحتاج مبلغًا معتمَدًا.")
        approved = _money(approved_amount)
        if approved <= 0 or approved >= claimed:
            raise ValueError("المبلغ المعتمَد جزئيًا يجب أن يكون أكبر من صفر وأقل من المطالَب به.")
    collected = claim.invoice.payments.filter(
        kind=VisitPayment.Kind.INSURANCE,
        status=VisitPayment.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    collected = _money(collected)
    if approved < collected:
        raise ValueError(
            f"المبلغ المعتمَد الجديد ({approved}) أقل من المحصَّل فعلًا من التأمين "
            f"({collected}) — الزيادة ({_money(collected - approved)}) يجب ردّها "
            "أولًا بعكس تحصيلها، ثم تسجيل القرار، حتى لا تصبح ذمة التأمين سالبة."
        )
    rejected = _money(claimed - approved)
    decision_date = _claim_event_date(decision_date, "تاريخ قرار المطالبة")
    if claim.submitted_date and decision_date < claim.submitted_date:
        raise ValueError(
            f"تاريخ القرار ({decision_date}) قبل تاريخ تقديم المطالبة ({claim.submitted_date}) — صحّح أحد التاريخين."
        )
    if rejected > 0:
        accounts = _accounts(claim.company)
        entry = post_journal(
            company=claim.company,
            entry_date=decision_date,
            description=f"إعادة تصنيف الجزء المرفوض من مطالبة التأمين {claim.number} على المريض",
            lines=[
                {"account": accounts["receivable"], "debit": rejected, "credit": Decimal("0")},
                {"account": accounts["insurance_receivable"], "debit": Decimal("0"), "credit": rejected},
            ],
            source_type="insurance_claim_rejection",
            source_id=claim.pk,
            created_by=actor,
            branch=claim.invoice.branch,
        )
        claim.journal_entry = entry
        invoice = claim.invoice
        invoice.patient_share = _money(invoice.patient_share + rejected)
        invoice.insurance_share = _money(invoice.insurance_share - rejected)
        invoice.save(update_fields=("patient_share", "insurance_share"))
    claim.approved_amount = approved
    claim.status = decision
    claim.decision_date = decision_date
    claim.decision_notes = notes
    claim.save(
        update_fields=(
            "approved_amount",
            "status",
            "decision_date",
            "decision_notes",
            "journal_entry",
        )
    )
    return claim


# ---------------------------------------------------------------------------
# دورة متابعة المطالبة بعد القرار: اعتراض / إعادة تقديم / تسوية
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="update",
    resource_type="insurance_claim",
    document=InsuranceClaim,
    source="claim_id",
    fields=INSURANCE_CLAIM_AUDIT_FIELDS,
    label_field="number",
    details=lambda before, after, result: {"event": "dispute", "decision_notes": result.decision_notes},
)
def dispute_insurance_claim(claim_id, notes="", *, company, actor=None) -> InsuranceClaim:
    """الاعتراض على قرار المطالبة (اعتماد جزئي/رفض/تعديل قرار التأمين)
    — ينقلها إلى حالة مستقلة DISPUTED بدل بقائها على القرار القديم."""
    claim = InsuranceClaim.objects.select_for_update().get(pk=claim_id, company=company)
    if claim.status not in (
        InsuranceClaim.Status.APPROVED,
        InsuranceClaim.Status.PARTIALLY_APPROVED,
        InsuranceClaim.Status.REJECTED,
    ):
        raise ValueError("لا يمكن الاعتراض على مطالبة في هذه الحالة.")
    claim.status = InsuranceClaim.Status.DISPUTED
    if notes:
        claim.decision_notes = notes
    claim.save(update_fields=("status", "decision_notes"))
    return claim


@transaction.atomic
@audited(
    action="submit",
    resource_type="insurance_claim",
    document=InsuranceClaim,
    source="claim_id",
    fields=INSURANCE_CLAIM_AUDIT_FIELDS,
    label_field="number",
    details=lambda before, after, result: {"event": "resubmit", "resubmission_count": result.resubmission_count},
)
def resubmit_insurance_claim(claim_id, *, company, actor=None, submitted_date=None) -> InsuranceClaim:
    """إعادة تقديم مطالبة مرفوضة أو معترَض عليها — تعود SUBMITTED
    ليُبت فيها من جديد. المطالبة كان جزءها المرفوض قد أُعيد تصنيفه
    على المريض بقيد (رفض كامل أو اعتماد جزئي)؛ إعادة التقديم تعكس
    ذلك القيد وتعيد الحصص (مريض/تأمين) إلى ما كانت عليه قبل القرار،
    فالقرار الجديد يبدأ من المبلغ المطالَب به كاملًا بلا ازدواج.

    قيد عكس إعادة التصنيف بتاريخ تنفيذ إعادة التقديم الفعلي لا تاريخ
    القرار: رفض جزئي في ديسمبر أُعيد تقديمه في يناير بعد إقفال
    ديسمبر يُعكس في يناير، فتبقى أرصدة ديسمبر التاريخية كما كانت
    وتعود الحصص الحالية إلى ما قبل القرار.
    """
    claim = (
        InsuranceClaim.objects.select_for_update()
        .select_related("company", "invoice")
        .get(pk=claim_id, company=company)
    )
    if claim.status not in (InsuranceClaim.Status.REJECTED, InsuranceClaim.Status.DISPUTED):
        raise ValueError("لا يمكن إعادة تقديم مطالبة ليست مرفوضة أو معترَضًا عليها.")
    # المريض قد يكون دفع الحصة المرفوضة كاملة (مثال: فاتورة 550
    # رُفضت مطالبتها فدفع 550) — إعادة التقديم تعيد حصته إلى 165
    # فيصبح مستحقه سالبًا، واعتماد المطالبة وتحصيل التأمين فوقها
    # يجمع 935 على فاتورة 550. الزيادة المدفوعة تُردّ أولًا بعكس
    # تحصيلها، ثم تُعاد إعادة التقديم من وضع نظيف.
    rejected = (
        _money(claim.claimed_amount - (claim.approved_amount or Decimal("0")))
        if claim.journal_entry_id
        else Decimal("0")
    )
    restored_patient_share = _money(claim.invoice.patient_share - rejected)
    patient_paid = claim.invoice.payments.filter(
        kind=VisitPayment.Kind.PATIENT,
        status=VisitPayment.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    patient_paid = _money(patient_paid)
    if patient_paid > restored_patient_share:
        raise ValueError(
            f"المريض دفع ({patient_paid}) أكثر من حصته بعد إعادة التقديم "
            f"({restored_patient_share}) — الزيادة ({_money(patient_paid - restored_patient_share)}) "
            "يجب ردّها أولًا بعكس تحصيلها، ثم إعادة تقديم المطالبة، "
            "حتى لا يتجاوز مجموع التحصيلات إجمالي الفاتورة."
        )
    if claim.journal_entry_id:
        entry = claim.journal_entry
        if entry.status == "POSTED":
            rejected = _money(claim.claimed_amount - (claim.approved_amount or Decimal("0")))
            reverse_journal(
                entry,
                created_by=actor,
                entry_date=max(clock_today(), entry.entry_date),
            )
            invoice = claim.invoice
            invoice.patient_share = _money(invoice.patient_share - rejected)
            invoice.insurance_share = _money(invoice.insurance_share + rejected)
            invoice.save(update_fields=("patient_share", "insurance_share"))
        claim.journal_entry = None
    claim.approved_amount = None
    claim.decision_date = None
    claim.decision_notes = ""
    claim.status = InsuranceClaim.Status.SUBMITTED
    claim.submitted_date = _claim_event_date(submitted_date, "تاريخ إعادة تقديم المطالبة")
    if claim.submitted_date < claim.invoice.invoice_date:
        raise ValueError(
            f"تاريخ إعادة التقديم ({claim.submitted_date}) قبل تاريخ الفاتورة "
            f"({claim.invoice.invoice_date}) — صحّح التاريخ."
        )
    claim.resubmission_count = (claim.resubmission_count or 0) + 1
    claim.save(
        update_fields=(
            "approved_amount",
            "decision_date",
            "decision_notes",
            "status",
            "submitted_date",
            "resubmission_count",
            "journal_entry",
        )
    )
    return claim


@transaction.atomic
@audited(
    action="update",
    resource_type="insurance_claim",
    document=InsuranceClaim,
    source="claim_id",
    fields=INSURANCE_CLAIM_AUDIT_FIELDS,
    label_field="number",
    details=claim_settled,
)
def settle_insurance_claim(claim_id, *, company, actor=None, settlement_date=None) -> InsuranceClaim:
    """تسوية مطالبة معتمَدة بعد اكتمال تحصيل المستحق التأميني —
    حالة مستقلة SETTLED تغلق دورة المتابعة."""
    claim = InsuranceClaim.objects.select_for_update().select_related("invoice").get(pk=claim_id, company=company)
    if claim.status not in (
        InsuranceClaim.Status.APPROVED,
        InsuranceClaim.Status.PARTIALLY_APPROVED,
    ):
        raise ValueError("لا يمكن تسوية مطالبة غير معتمَدة.")
    if insurance_outstanding(claim.invoice) != Decimal("0"):
        raise ValueError("لا يمكن تسوية المطالبة قبل تحصيل المستحق التأميني كاملًا.")
    settled_on = _claim_event_date(settlement_date, "تاريخ تسوية المطالبة")
    if claim.decision_date and settled_on < claim.decision_date:
        raise ValueError(
            f"تاريخ التسوية ({settled_on}) قبل تاريخ قرار المطالبة ({claim.decision_date}) — صحّح أحد التاريخين."
        )
    last_collection = claim.invoice.payments.filter(
        kind=VisitPayment.Kind.INSURANCE,
        status=VisitPayment.Status.POSTED,
    ).aggregate(last=Max("payment_date"))["last"]
    if last_collection and settled_on < last_collection:
        raise ValueError(f"تاريخ التسوية ({settled_on}) قبل آخر تحصيل تأمين ({last_collection}) — تسوية تسبق ما تُسوّيه.")
    claim.status = InsuranceClaim.Status.SETTLED
    claim.settlement_date = settled_on
    claim.save(update_fields=("status", "settlement_date"))
    return claim


# ---------------------------------------------------------------------------
# بند ٥١ — الباقات والسلف ومخصص المطالبات
# ---------------------------------------------------------------------------

# إيرادات مقدمة من المرضى: التزام الباقات والسلف قبل تقديم الخدمة.
# حساب مستقل عن 2140 (إيرادات مقدمة من العملاء) حتى تبقى مطابقة 2140
# مع دفتر سلف العملاء نظيفة.
PATIENT_DEFERRED_REVENUE_CODE = "2145"
CLAIMS_PROVISION_CODE = "2150"
CLAIMS_PROVISION_EXPENSE_CODE = "6490"


def _patient_deferred_account(company, chosen=None):
    return resolve_tree_account(company, PATIENT_DEFERRED_REVENUE_CODE, chosen, label="إيرادات مقدمة من المرضى: ")


def medical_settings(company):
    """إعدادات الموديول الطبي للشركة (تُنشأ بالافتراضي عند أول طلب)."""
    from .models import MedicalSettings

    row, _created = MedicalSettings.objects.get_or_create(company=company)
    return row


def _expired_package_revenue_account(company):
    """حساب «إيرادات باقات منتهية» (4315) — ربط على إعدادات المحاسبة.

    الاعتراف بمتبقي باقة انتهت صلاحيتها لا يُخلط بإيراد الخدمة العادي
    (4310) حتى يظهر بندًا مستقلًا في قائمة الدخل. الربط يُنشأ تلقائيًا
    ويبقى قابلًا للتغيير من ربط الحسابات المحاسبية.
    """
    from accounting.services import accounting_settings, get_or_create_account

    settings_row = accounting_settings(company)
    account = settings_row.expired_package_revenue_account
    if account is not None:
        return account
    account = get_or_create_account(company, "4315")
    settings_row.expired_package_revenue_account = account
    settings_row.save(update_fields=["expired_package_revenue_account", "updated_at"])
    return account


def _package_revenue_account(company, package):
    """حساب إيراد الباقة: حساب التعريف إن وُجد، وإلا 4310."""
    account = package.revenue_account if package is not None and package.revenue_account_id else None
    if account is not None:
        if account.company_id != company.pk:
            raise ValueError("حساب إيراد الباقة يتبع شركة أخرى.")
        return account
    return get_or_create_account(company, "4310")


def _package_unit_amount(sale, sequence) -> Decimal:
    """قيمة الوحدة المستهلكة = السعر ÷ الزيارات، والباقي على آخر وحدة.

    القسمة النصفية على كل وحدة تترك قروشًا في الالتزام بعد آخر زيارة
    (10,000 ÷ 3 = 3,333.33 × 3 = 9,999.99)، فيبقى 2145 بلا رصيد يقابله.
    آخر وحدة تأخذ الفرق، فيصل مجموع المعترف به إلى السعر تمامًا.
    """
    total = _money(sale.price)
    units = int(sale.visits_included or 0)
    if units <= 0:
        raise ValueError("الباقة بلا زيارات — لا قيمة لوحدة.")
    base = _money(total / Decimal(units))
    if int(sequence) == units:
        return _money(total - base * Decimal(units - 1))
    return base


def _patient_advance_status(advance) -> str:
    """حالة السلفة من رصيديها: المخصص والمردود."""
    remaining = advance.remaining_amount
    if remaining <= 0:
        if advance.refunded_amount >= advance.amount:
            return PatientAdvance.Status.REFUNDED
        return PatientAdvance.Status.ALLOCATED
    if advance.refunded_amount > 0:
        return PatientAdvance.Status.PARTIALLY_REFUNDED
    if advance.allocated_amount > 0:
        return PatientAdvance.Status.PARTIALLY_ALLOCATED
    return PatientAdvance.Status.OPEN


# --- الباقات ---------------------------------------------------------------


@transaction.atomic
def sell_patient_package(
    *,
    company,
    branch,
    patient,
    package,
    treasury_account,
    purchase_date=None,
    notes="",
    created_by=None,
    confirm_negative_treasury=None,
    ledger_account=None,
) -> PatientPackage:
    """بيع باقة لمريض: مدين الخزينة / دائن 2145 إيرادات مقدمة.

    لا إيراد عند البيع: الخدمة لم تُقدَّم بعد، فالقيد التزام. والإيراد
    يُعترف به وحدةً وحدة عند كل استهلاك (consume_patient_package).
    """
    from treasury.services import post_treasury_transaction

    if package.company_id != company.pk:
        raise ValueError("الباقة تتبع شركة أخرى.")
    if not package.is_active:
        raise ValueError("الباقة غير نشطة — لا تُباع.")
    if branch is None or branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    if patient.company_id != company.pk:
        raise ValueError("المريض لا يتبع هذه الشركة.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع الباقة لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    purchase_date = purchase_date or clock_today()
    if isinstance(purchase_date, str):
        purchase_date = datetime.date.fromisoformat(purchase_date)
    if purchase_date > clock_today():
        raise ValueError(f"تاريخ الشراء ({purchase_date}) في المستقبل — لا يُسجَّل بيع لم يحدث.")
    deferred = _patient_deferred_account(company, ledger_account)
    number = _next_number(company, "patient_package_counter", "MPKG")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=_money(package.price),
        transaction_date=purchase_date,
        description=f"باقة علاجية {package.name} — {patient.name} — {number}",
        counterpart_account=deferred,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=branch,
    )
    expires_on = None
    if package.validity_days:
        expires_on = purchase_date + datetime.timedelta(days=int(package.validity_days))
    sale = PatientPackage.objects.create(
        company=company,
        branch=branch,
        patient=patient,
        package=package,
        number=number,
        purchase_date=purchase_date,
        price=_money(package.price),
        visits_included=int(package.visits_included),
        expires_on=expires_on,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        ledger_account=deferred,
        journal_entry=txn.journal_entry if txn is not None else None,
        notes=notes,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="patient_package",
        object_id=sale.pk,
        branch=branch,
        label=number,
        details={
            "amount": str(sale.price),
            "patient_id": patient.pk,
            "package_id": package.pk,
            "visits": sale.visits_included,
            "branch_id": branch.pk,
        },
    )
    return sale


def patient_active_package(patient, *, on_date=None):
    """الباقة الصالحة للاستهلاك الآن: الأقدم شراءً أولًا (الأقرب انتهاءً)."""
    on_date = on_date or clock_today()
    rows = PatientPackage.objects.filter(
        patient=patient,
        company_id=patient.company_id,
        status=PatientPackage.Status.ACTIVE,
    ).order_by("expires_on", "purchase_date", "id")
    for sale in rows:
        if sale.is_usable_on(on_date):
            return sale
    return None


@transaction.atomic
def consume_patient_package(
    sale, *, visit=None, invoice=None, day=None, actor=None, notes=""
) -> PatientPackageConsumption:
    """استهلاك زيارة من باقة: مدين 2145 / دائن الإيراد بقيمة الوحدة.

    هذه هي لحظة الاعتراف بالإيراد (الخدمة قُدِّمت)، لا لحظة القبض.
    """
    sale = PatientPackage.objects.select_for_update().select_related("package", "company").get(pk=sale.pk)
    day = day or (invoice.invoice_date if invoice is not None else None) or clock_today()
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    if sale.status == PatientPackage.Status.REVERSED:
        raise ValueError("الباقة معكوسة — لا استهلاك منها.")
    if sale.remaining_visits <= 0:
        raise ValueError(f"الباقة {sale.number} استُهلكت بالكامل — لا زيارة متبقية.")
    if sale.expires_on is not None and day > sale.expires_on:
        raise ValueError(f"الباقة {sale.number} انتهت صلاحيتها في {sale.expires_on} — لا تُستهلك بعدها.")
    if invoice is not None and invoice.visit.patient_id != sale.patient_id:
        raise ValueError("الباقة لمريض آخر — لا تُستهلك على فاتورة غيره.")
    sequence = int(sale.visits_used) + 1
    amount = _package_unit_amount(sale, sequence)
    deferred = _patient_deferred_account(sale.company, sale.ledger_account)
    revenue = _package_revenue_account(sale.company, sale.package)
    entry = None
    if amount > 0:
        entry = post_journal(
            company=sale.company,
            entry_date=day,
            description=f"استهلاك زيارة {sequence} من باقة {sale.number} — {sale.patient.name}",
            lines=[
                {"account": deferred, "debit": amount, "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": amount},
            ],
            source_type="patient_package_consumption",
            source_id=str(sale.pk),
            created_by=actor,
            branch=sale.branch,
        )
    consumption = PatientPackageConsumption.objects.create(
        patient_package=sale,
        sequence=sequence,
        visit=visit,
        invoice=invoice,
        consumption_date=day,
        amount=amount,
        journal_entry=entry,
        notes=notes,
        created_by=actor,
    )
    sale.visits_used = sequence
    if sale.remaining_visits <= 0:
        sale.status = PatientPackage.Status.EXHAUSTED
    sale.save(update_fields=("visits_used", "status"))
    log_action(
        user=actor,
        company=sale.company,
        action="consume",
        resource_type="patient_package",
        object_id=sale.pk,
        branch=sale.branch,
        label=sale.number,
        details={
            "sequence": sequence,
            "amount": str(amount),
            "remaining_visits": sale.remaining_visits,
            "invoice": invoice.pk if invoice is not None else None,
            "entry": entry.pk if entry is not None else None,
        },
    )
    return consumption


@transaction.atomic
def reverse_patient_package_consumption(
    consumption, *, actor=None, entry_date=None, reason=""
) -> PatientPackageConsumption:
    """عكس استهلاك: قيد عكسي يعيد الوحدة إلى الباقة والالتزام إلى 2145."""
    consumption = PatientPackageConsumption.objects.select_for_update().get(pk=consumption.pk)
    if consumption.reversed:
        raise ValueError("الاستهلاك معكوس بالفعل.")
    sale = PatientPackage.objects.select_for_update().get(pk=consumption.patient_package_id)
    if consumption.journal_entry_id:
        reverse_journal(
            consumption.journal_entry,
            created_by=actor,
            entry_date=entry_date or max(clock_today(), consumption.journal_entry.entry_date),
        )
    consumption.reversed = True
    consumption.save(update_fields=("reversed",))
    sale.visits_used = max(int(sale.visits_used) - 1, 0)
    if sale.status == PatientPackage.Status.EXHAUSTED and sale.remaining_visits > 0:
        sale.status = PatientPackage.Status.ACTIVE
    sale.save(update_fields=("visits_used", "status"))
    log_action(
        user=actor,
        company=sale.company,
        action="reverse",
        resource_type="patient_package",
        object_id=sale.pk,
        branch=sale.branch,
        label=sale.number,
        details={
            "consumption": consumption.pk,
            "amount": str(consumption.amount),
            "remaining_visits": sale.remaining_visits,
            "reason": reason,
        },
    )
    return consumption


@transaction.atomic
def settle_expired_patient_package(
    sale_id,
    *,
    company,
    mode,
    actor=None,
    treasury_account=None,
    settlement_date=None,
    notes="",
    confirm_negative_treasury=None,
) -> PatientPackage:
    """تسوية باقة انتهت صلاحيتها وبقي منها رصيد: اعتراف إيراد أو رد نقدي.

    كانت الباقة المنتهية بمتبقٍّ تبقى التزامًا على 2145 للأبد: الاستهلاك بعد
    الانتهاء مرفوض بحق، وعكس البيع مرفوض لوجود استهلاك قائم، ولا مسار
    للتخلص من المتبقي. هنا يُسوّى المتبقي بتاريخ الانتهاء بإرادة المستخدم:
    - mode="revenue": الاعتراف بالمتبقي إيرادًا (مدين 2145 / دائن الإيراد).
    - mode="refund": رد المتبقي نقدًا (مدين 2145 / دائن الخزينة).
    والحالة تصير EXPIRED فلا تُستهلك ولا تُسوّى مرة ثانية.
    """
    sale = PatientPackage.objects.select_for_update().get(pk=sale_id, company=company)
    if sale.status == PatientPackage.Status.REVERSED:
        raise ValueError("الباقة معكوسة — لا تسوية لها.")
    if sale.status == PatientPackage.Status.EXPIRED:
        raise ValueError("الباقة مسوّاة بالفعل (منتهية).")
    if sale.expires_on is None:
        raise ValueError("الباقة بلا تاريخ انتهاء — لا تنتهي صلاحيتها ولا تُسوّى بهذا المسار.")
    day = settlement_date or clock_today()
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    if day <= sale.expires_on:
        raise ValueError(f"الباقة {sale.number} لم تنتهِ صلاحيتها بعد (تنتهي {sale.expires_on}).")
    remaining = (Decimal(sale.price) - sale.consumed_value).quantize(Decimal("0.01"))
    if remaining <= 0:
        raise ValueError(f"الباقة {sale.number} بلا رصيد متبقٍّ — لا تسوية.")
    deferred = _patient_deferred_account(sale.company, sale.ledger_account)
    mode = (mode or "").strip().lower()
    if mode == "revenue":
        # قرار المحاسبة: المتبقي عند الانتهاء إيراد مستقل على «إيرادات
        # باقات منتهية» (4315)، لا إيراد الخدمة (4310) — يظهر بندًا منفصلًا
        # في قائمة الدخل، وقابل للعكس بقيد عكسي لو قررت الشركة ردّه.
        revenue = _expired_package_revenue_account(sale.company)
        lines = [
            {"account": deferred, "debit": remaining, "credit": Decimal("0")},
            {"account": revenue, "debit": Decimal("0"), "credit": remaining},
        ]
        description = f"اعتراف بمتبقي باقة منتهية {sale.number} — {sale.patient.name}"
    elif mode == "refund":
        if treasury_account is None:
            raise ValueError("رد المتبقي يحتاج حساب خزينة.")
        if treasury_account.company_id != company.pk:
            raise ValueError("حساب الخزينة لا ينتمي لهذه الشركة.")
        lines = [
            {"account": deferred, "debit": remaining, "credit": Decimal("0")},
            {"account": treasury_account.account, "debit": Decimal("0"), "credit": remaining},
        ]
        description = f"رد متبقي باقة منتهية {sale.number} — {sale.patient.name}"
    else:
        raise ValueError("حدد طريقة التسوية: revenue (اعتراف إيراد) أو refund (رد نقدي).")
    entry = post_journal(
        company=sale.company,
        entry_date=day,
        description=description,
        lines=lines,
        source_type="patient_package_expiry",
        source_id=str(sale.pk),
        created_by=actor,
        branch=sale.branch,
        confirm_negative_treasury=confirm_negative_treasury,
    )
    sale.status = PatientPackage.Status.EXPIRED
    sale.save(update_fields=("status",))
    log_action(
        user=actor,
        company=sale.company,
        action="settle_expired",
        resource_type="patient_package",
        object_id=sale.pk,
        branch=sale.branch,
        label=sale.number,
        details={"mode": mode, "amount": str(remaining), "entry": entry.pk},
    )
    return sale


def settle_expired_packages_by_policy(company, as_of=None, actor=None):
    """يطبّق سياسة انتهاء الباقة على كل باقة منتهية فعّالة بمتبقٍّ.

    - `revenue` (الافتراضي): اعتراف بالمتبقي إيرادًا على 4315 وتصفير 2145.
    - `none`: لا قيد — المتبقي يبقى التزامًا حتى قرار يدوي.
    - الرد النقدي ليس سياسة: لا يخرج مال بلا قرار مستخدم صريح.

    إعادة التشغيل آمنة: الباقة تصير EXPIRED فلا تُلتقط مرة ثانية.
    """
    from .models import MedicalSettings

    row = medical_settings(company)
    if row.package_expiry_policy != MedicalSettings.PackageExpiryPolicy.REVENUE:
        return []
    day = as_of or clock_today()
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    settled = []
    candidates = PatientPackage.objects.filter(
        company=company,
        status=PatientPackage.Status.ACTIVE,
        expires_on__lt=day,
    ).order_by("id")
    for sale in candidates:
        remaining = (Decimal(sale.price) - sale.consumed_value).quantize(Decimal("0.01"))
        if remaining <= 0:
            continue
        settled.append(
            settle_expired_patient_package(
                sale.pk,
                company=company,
                mode="revenue",
                actor=actor,
                settlement_date=day,
            )
        )
    return settled


@transaction.atomic
def reverse_patient_package(
    sale_id, *, company, actor=None, reason="", confirm_negative_treasury=None
) -> PatientPackage:
    """عكس بيع الباقة: عكس قيد القبض — مرفوض ما دام استهلاك قائم."""
    sale = PatientPackage.objects.select_for_update().get(pk=sale_id, company=company)
    if sale.status == PatientPackage.Status.REVERSED:
        raise ValueError("الباقة معكوسة بالفعل.")
    if sale.consumptions.filter(reversed=False).exists():
        raise ValueError("الباقة مستهلكة جزئيًا — اعكس استهلاكاتها أولًا ثم اعكس البيع.")
    txn = sale.treasury_transaction
    if txn is not None and txn.journal_entry_id:
        # العكس من مستند الخزينة نفسه (from_document): القيد العكسي يحمل وسم
        # treasury_reversal كباقي عكوس الخزينة، فيُقرأ في شاشتها وتقاريرها
        # كعكس حركة لا كقيد يدوي خارج الخزينة. رصيد الخزينة يُردّ في الحالتين.
        reverse_treasury_transaction(
            txn,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            from_document=True,
        )
    sale.status = PatientPackage.Status.REVERSED
    sale.save(update_fields=("status",))
    log_action(
        user=actor,
        company=company,
        action="reverse",
        resource_type="patient_package",
        object_id=sale.pk,
        branch=sale.branch,
        label=sale.number,
        details={"amount": str(sale.price), "reason": reason, "patient_id": sale.patient_id},
    )
    return sale


# --- سلف المرضى ------------------------------------------------------------


@transaction.atomic
def create_patient_advance(
    *,
    company,
    branch,
    patient,
    treasury_account,
    amount,
    advance_date=None,
    notes="",
    created_by=None,
    confirm_negative_treasury=None,
    ledger_account=None,
) -> PatientAdvance:
    """دفعة مقدمة من مريض: قبض خزينة مقابل التزام إيراد مقدم 2145.

    لا تمس ذمم المرضى (1100) ولا الإيراد — الالتزام يبقى حتى يُخصم على
    فاتورة (allocate_patient_advance) أو يُرد.
    """
    from treasury.services import post_treasury_transaction

    amount = _money(amount)
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    if branch is None or branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    if patient.company_id != company.pk:
        raise ValueError("المريض لا يتبع هذه الشركة.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع السلفة لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    advance_date = advance_date or clock_today()
    if isinstance(advance_date, str):
        advance_date = datetime.date.fromisoformat(advance_date)
    if advance_date > clock_today():
        raise ValueError(f"تاريخ السلفة ({advance_date}) في المستقبل — لا يُقبض مبلغ لم يحدث.")
    deferred = _patient_deferred_account(company, ledger_account)
    number = _next_number(company, "patient_advance_counter", "PADV")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=advance_date,
        description=f"دفعة مقدمة من المريض {patient.name} — {number}",
        counterpart_account=deferred,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=branch,
    )
    advance = PatientAdvance.objects.create(
        company=company,
        branch=branch,
        patient=patient,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        ledger_account=deferred,
        number=number,
        advance_date=advance_date,
        amount=amount,
        notes=notes,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="patient_advance",
        object_id=advance.pk,
        branch=branch,
        label=number,
        details={"amount": str(amount), "patient_id": patient.pk, "branch_id": branch.pk},
    )
    return advance


def _patient_advance_allocation_fx(company, invoice, amount):
    """المبلغ الأجنبي والقيمة الدفترية لتخصيص سلفة على فاتورة زيارة أجنبية.

    السلفة بالجنيه والذمة بعملة الفاتورة، فيُقيَّد الأجنبي = المبلغ ÷ سعر
    الفاتورة، وسعر القيد يُضبط على المبلغ ÷ الأجنبي ليبقى الأساسي = الأجنبي
    × السعر بمليم التقريب.

    فواتير الزيارة لا تدخل إعادة التقييم في currency (لا VisitInvoice هناك)،
    فالقيمة الدفترية للجزء المسدد = أصله بالأساسي، وفرق الصرف المحقق صفر
    اليوم — لكنه محسوب صريحًا، فأي إعادة تقييم تُضاف لفواتير الزيارة لاحقًا
    تُظهر الفرق هنا بدل أن يعلق في 2145.
    """
    if not invoice.currency_id or invoice.currency_id == company.currency_id:
        return None
    rate = Decimal(str(invoice.exchange_rate or 0))
    if rate <= 0:
        return None
    fc = (Decimal(str(amount)) / rate).quantize(CENT, rounding=ROUND_HALF_UP)
    if fc <= 0:
        return None
    settled_base = (fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    carrying_settled = settled_base
    realized = (Decimal(str(amount)) - carrying_settled).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "fc_settled": fc,
        "rate": (Decimal(str(amount)) / fc).quantize(Decimal("0.000001")),
        "settled_original_base": settled_base,
        "carrying_settled": carrying_settled,
        "realized_signed": realized,
    }


def _post_patient_advance_allocation(
    advance, invoice, amount, *, allocation_date, notes="", created_by=None, origin="AUTO", fx=None
):
    """قيد التخصيص: مدين 2145 / دائن 1100 — يسدّد ذمة الفاتورة بلا إيراد.

    بند ٤٧ (عملة الفاتورة): السلفة تُقبض بالعملة الأساسية وذمة الفاتورة
    الأجنبية مسجَّلة بعملتها بسعر يوم الفاتورة. القيد الأجنبي يحمل المبلغ
    بالأجنبي (مدين 2145 / دائن 1100) فيُقفل نصيب الذمة الأجنبية، وأي فرق
    بين النقد والقيمة الدفترية يُرحَّل في قيد مستقل بالعملة الأساسية على
    4710/5710 — لا يبقى فرق معلّقًا في 2145.
    """
    if fx is None:
        fx = _patient_advance_allocation_fx(advance.company, invoice, amount)
    deferred = _patient_deferred_account(advance.company, advance.ledger_account)
    receivable = customer_control_account(advance.company)
    if fx is not None:
        entry = post_journal(
            company=advance.company,
            entry_date=allocation_date,
            description=f"تخصيص سلفة {advance.number} على فاتورة زيارة {invoice.number or invoice.pk}",
            lines=[
                {
                    "account": deferred,
                    "debit": amount,
                    "credit": Decimal("0"),
                    "debit_fc": fx["fc_settled"],
                    "credit_fc": Decimal("0"),
                },
                {
                    "account": receivable,
                    "debit": Decimal("0"),
                    "credit": amount,
                    "debit_fc": Decimal("0"),
                    "credit_fc": fx["fc_settled"],
                },
            ],
            source_type="patient_advance_allocation",
            source_id=str(advance.pk),
            created_by=created_by,
            branch=invoice.branch,
            currency=invoice.currency,
            exchange_rate=fx["rate"],
        )
    else:
        entry = post_journal(
            company=advance.company,
            entry_date=allocation_date,
            description=f"تخصيص سلفة {advance.number} على فاتورة زيارة {invoice.number or invoice.pk}",
            lines=[
                {"account": deferred, "debit": amount, "credit": Decimal("0")},
                {"account": receivable, "debit": Decimal("0"), "credit": amount},
            ],
            source_type="patient_advance_allocation",
            source_id=str(advance.pk),
            created_by=created_by,
            branch=invoice.branch,
        )
    allocation = PatientAdvanceAllocation.objects.create(
        advance=advance,
        invoice=invoice,
        amount=amount,
        allocation_date=allocation_date,
        origin=origin,
        journal_entry=entry,
        settled_fc=fx["fc_settled"] if fx else None,
        settled_base=(fx.get("settled_original_base") or amount) if fx else None,
        carrying_settled=(fx.get("carrying_settled") or amount) if fx else None,
        notes=notes,
        created_by=created_by,
    )
    # فرق الصرف المحقق: النقد (السلفة) مقابل القيمة الدفترية للجزء المسدد.
    # قيد الأجنبي يلزمه توازن بالأجنبي، والفرق بالأساسي وحده، فيُرحّل في
    # قيد مستقل بالعملة الأساسية على 4710/5710 — كما في إيصال العميل.
    if fx is not None and fx.get("realized_signed"):
        realized = Decimal(str(fx["realized_signed"]))
        if realized != 0:
            realized_lines = (
                [
                    {
                        "account": linked_account(advance.company, "realized_fx_loss_account"),
                        "debit": -realized,
                        "credit": Decimal("0"),
                    },
                    {"account": receivable, "debit": Decimal("0"), "credit": -realized},
                ]
                if realized < 0
                else [
                    {"account": receivable, "debit": realized, "credit": Decimal("0")},
                    {
                        "account": linked_account(advance.company, "realized_fx_gain_account"),
                        "debit": Decimal("0"),
                        "credit": realized,
                    },
                ]
            )
            post_journal(
                company=advance.company,
                entry_date=allocation_date,
                description=(
                    f"فرق عملة محقق — تخصيص سلفة {advance.number} على فاتورة زيارة {invoice.number or invoice.pk}"
                ),
                lines=realized_lines,
                source_type="patient_advance_allocation_fx",
                source_id=str(allocation.pk),
                created_by=created_by,
                branch=invoice.branch,
            )
    advance.allocated_amount = _money(Decimal(advance.allocated_amount) + amount)
    advance.status = _patient_advance_status(advance)
    advance.save(update_fields=("allocated_amount", "status"))
    log_action(
        user=created_by,
        company=advance.company,
        action="allocate",
        resource_type="patient_advance",
        object_id=advance.pk,
        branch=advance.branch,
        label=advance.number,
        details={
            "amount": str(amount),
            "invoice": invoice.pk,
            "origin": origin,
            "entry": entry.pk if entry is not None else None,
        },
    )
    return allocation


@transaction.atomic
def allocate_patient_advance(
    advance, *, invoice, amount=None, allocation_date=None, notes="", created_by=None
) -> PatientAdvanceAllocation:
    """تخصيص سلفة على فاتورة زيارة مرحّلة — بمبلغ محدد أو بالمستحق كله."""
    advance = PatientAdvance.objects.select_for_update().get(pk=advance.pk)
    invoice = VisitInvoice.objects.select_for_update().get(pk=invoice.pk)
    if advance.status == PatientAdvance.Status.REVERSED:
        raise ValueError("السلفة معكوسة — لا تخصيص منها.")
    if invoice.company_id != advance.company_id:
        raise ValueError("الفاتورة تتبع شركة أخرى.")
    if invoice.visit.patient_id != advance.patient_id:
        raise ValueError("السلفة لمريض آخر — لا تُخصم من فاتورة غيره.")
    if invoice.status != VisitInvoice.Status.POSTED:
        raise ValueError("لا يُخصَّص سلفة على فاتورة غير مرحّلة.")
    # المقارنة بالأساسي دائمًا: السلفة بالجنيه، ومستحق الفاتورة الأجنبية
    # بعملة الفاتورة — مقارنة الرقمين مباشرة ترفض تخصيصًا صحيحًا.
    rate = _invoice_base_rate(invoice)
    outstanding = _money(patient_outstanding(invoice) * rate)
    if outstanding <= 0:
        raise ValueError("لا مستحق على الفاتورة — لا شيء يُخصَّص.")
    remaining = advance.remaining_amount
    if remaining <= 0:
        raise ValueError("السلفة مستهلكة بالكامل — لا رصيد يُخصَّص.")
    amount = _money(amount) if amount is not None else min(outstanding, remaining)
    if amount <= 0:
        raise ValueError("مبلغ التخصيص يجب أن يكون أكبر من صفر.")
    if amount > remaining:
        raise ValueError(f"مبلغ التخصيص ({amount}) أكبر من رصيد السلفة ({remaining}).")
    if amount > outstanding:
        raise ValueError(f"مبلغ التخصيص ({amount}) أكبر من مستحق الفاتورة ({outstanding}).")
    allocation_date = allocation_date or clock_today()
    if isinstance(allocation_date, str):
        allocation_date = datetime.date.fromisoformat(allocation_date)
    if allocation_date < invoice.invoice_date:
        raise ValueError("تاريخ التخصيص لا يسبق تاريخ الفاتورة.")
    return _post_patient_advance_allocation(
        advance,
        invoice,
        amount,
        allocation_date=allocation_date,
        notes=notes,
        created_by=created_by,
        origin=PatientAdvanceAllocation.Origin.MANUAL,
        fx=_patient_advance_allocation_fx(advance.company, invoice, amount),
    )


@transaction.atomic
def consume_patient_advances_on_invoice(invoice, user=None):
    """استهلاك تلقائي لسلف المريض على الفاتورة المرحّلة — الأقدم أولًا.

    نفس سياسة سلف العملاء في retail: السلفة المفتوحة تُسدد أقرب فاتورة
    مستحقة، فلا تبقى ذمة على المريض وسلفة مفتوحة في الوقت نفسه.
    """
    if invoice.status != VisitInvoice.Status.POSTED:
        return []
    allocations = []
    # بالأساسي: السلفة بالجنيه ومستحق الفاتورة الأجنبية بعملة الفاتورة.
    rate = _invoice_base_rate(invoice)
    outstanding = _money(patient_outstanding(invoice) * rate)
    if outstanding <= 0:
        return allocations
    advances = (
        PatientAdvance.objects.select_for_update()
        .filter(
            company_id=invoice.company_id,
            patient_id=invoice.visit.patient_id,
            status__in=(
                PatientAdvance.Status.OPEN,
                PatientAdvance.Status.PARTIALLY_ALLOCATED,
                PatientAdvance.Status.PARTIALLY_REFUNDED,
            ),
        )
        .order_by("advance_date", "id")
    )
    for advance in advances:
        if outstanding <= 0:
            break
        remaining = advance.remaining_amount
        if remaining <= 0:
            continue
        amount = min(outstanding, remaining)
        _post_patient_advance_allocation(
            advance,
            invoice,
            amount,
            allocation_date=max(invoice.invoice_date, advance.advance_date),
            notes="تخصيص تلقائي عند ترحيل الفاتورة",
            created_by=user,
            origin=PatientAdvanceAllocation.Origin.AUTO,
        )
        outstanding = _money(outstanding - amount)
        allocations.append(amount)
    return allocations


@transaction.atomic
def reverse_patient_advance_allocation(
    allocation, *, created_by=None, entry_date=None, reason=""
) -> PatientAdvanceAllocation:
    """عكس تخصيص: القيد العكسي يعيد الالتزام إلى 2145 والذمة إلى 1100."""
    allocation = PatientAdvanceAllocation.objects.select_for_update().get(pk=allocation.pk)
    if allocation.reversed:
        raise ValueError("التخصيص معكوس بالفعل.")
    advance = PatientAdvance.objects.select_for_update().get(pk=allocation.advance_id)
    if allocation.journal_entry_id:
        reversal = reverse_journal(
            allocation.journal_entry,
            created_by=created_by,
            entry_date=entry_date or max(clock_today(), allocation.journal_entry.entry_date),
        )
        # قيد فرق الصرف المرتبط بالتخصيص يُعكس معه: بدونه يبقى الفرق
        # المحقق قائمًا بعد إلغاء التخصيص، ويظهر في 4710/5710 بلا مستند.
        from accounting.models import JournalEntry

        for extra in JournalEntry.objects.filter(
            company_id=advance.company_id,
            source_type="patient_advance_allocation_fx",
            source_id=str(allocation.pk),
            status=JournalEntry.Status.POSTED,
            reversal_of__isnull=True,
        ).order_by("pk"):
            reverse_journal(extra, created_by=created_by, entry_date=reversal.entry_date)
    allocation.reversed = True
    allocation.save(update_fields=("reversed",))
    advance.allocated_amount = _money(Decimal(advance.allocated_amount) - Decimal(allocation.amount))
    if advance.allocated_amount < 0:
        advance.allocated_amount = Decimal("0")
    advance.status = _patient_advance_status(advance)
    advance.save(update_fields=("allocated_amount", "status"))
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse",
        resource_type="patient_advance",
        object_id=advance.pk,
        branch=advance.branch,
        label=advance.number,
        details={"allocation": allocation.pk, "amount": str(allocation.amount), "reason": reason},
    )
    return allocation


@transaction.atomic
def refund_patient_advance(
    advance,
    *,
    amount,
    refund_date=None,
    treasury_account=None,
    notes="",
    created_by=None,
    confirm_negative_treasury=None,
) -> PatientAdvanceRefund:
    """رد جزئي/كلي من سلفة: مدين 2145 / دائن الخزينة.

    السقف هو الرصيد غير المخصص وغير المردود، فيبقى الالتزام المتبقي قائمًا.
    """
    from treasury.services import post_treasury_transaction

    amount = _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الرد يجب أن يكون أكبر من صفر.")
    advance = PatientAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == PatientAdvance.Status.REVERSED:
        raise ValueError("السلفة معكوسة — لا يمكن الرد منها.")
    remaining = advance.remaining_amount
    if amount > remaining:
        raise ValueError(f"مبلغ الرد ({amount}) أكبر من الرصيد غير المستهلك من السلفة ({remaining}).")
    treasury_account = treasury_account or advance.treasury_account
    if treasury_account.company_id != advance.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى شركة السلفة.")
    if treasury_account.branch_id is not None and treasury_account.branch_id != advance.branch_id:
        raise ValueError("حساب الخزينة لا يطابق فرع السلفة — اختر خزينة من نفس الفرع.")
    refund_date = refund_date or clock_today()
    if isinstance(refund_date, str):
        refund_date = datetime.date.fromisoformat(refund_date)
    if refund_date < advance.advance_date:
        raise ValueError("تاريخ الرد لا يسبق تاريخ السلفة.")
    txn = post_treasury_transaction(
        company=advance.company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=refund_date,
        description=f"رد من سلفة المريض {advance.patient.name} — {advance.number}",
        counterpart_account=_patient_deferred_account(advance.company, advance.ledger_account),
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=advance.branch,
    )
    refund = PatientAdvanceRefund.objects.create(
        advance=advance,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        amount=amount,
        refund_date=refund_date,
        journal_entry=txn.journal_entry if txn is not None else None,
        notes=notes,
        created_by=created_by,
    )
    advance.refunded_amount = _money(Decimal(advance.refunded_amount) + amount)
    advance.status = _patient_advance_status(advance)
    advance.save(update_fields=("refunded_amount", "status"))
    log_action(
        user=created_by,
        company=advance.company,
        action="refund",
        resource_type="patient_advance",
        object_id=advance.pk,
        branch=advance.branch,
        label=advance.number,
        details={"amount": str(amount), "refund": refund.pk, "status": advance.status},
    )
    return refund


@transaction.atomic
def reverse_patient_advance(
    advance_id, *, company, actor=None, reason="", confirm_negative_treasury=None
) -> PatientAdvance:
    """عكس السلفة نفسها: عكس قيد القبض — مرفوض ما دام عليها تخصيص أو رد."""
    advance = PatientAdvance.objects.select_for_update().get(pk=advance_id, company=company)
    if advance.status == PatientAdvance.Status.REVERSED:
        raise ValueError("السلفة معكوسة بالفعل.")
    if advance.allocated_amount > 0:
        raise ValueError("السلفة مخصصة على فواتير — اعكس تخصيصاتها أولًا ثم اعكس السلفة.")
    if advance.refunded_amount > 0:
        raise ValueError("السلفة مردود منها للمريض — اعكس الردود أولًا ثم اعكس السلفة.")
    txn = advance.treasury_transaction
    if txn is not None and txn.journal_entry_id:
        # نفس مسار الباقة: عكس حركة الخزينة من مستندها الموسوم.
        reverse_treasury_transaction(
            txn,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            from_document=True,
        )
    advance.status = PatientAdvance.Status.REVERSED
    advance.save(update_fields=("status",))
    log_action(
        user=actor,
        company=company,
        action="reverse",
        resource_type="patient_advance",
        object_id=advance.pk,
        branch=advance.branch,
        label=advance.number,
        details={"amount": str(advance.amount), "reason": reason, "patient_id": advance.patient_id},
    )
    return advance


# --- مخصص مطالبات التأمين --------------------------------------------------


def insurance_receivable_open(company, as_of_date) -> Decimal:
    """رصيد 1120 المفتوح في تاريخ: مدين ناقص دائن من القيود المرحّلة.

    المخصص يُقاس على ما هو قائم فعلًا في الدفاتر لا على مجموع المطالبات
    النظرية، فلو حُصّلت مطالبة أو أُعيد تصنيفها نقص الأساس تلقائيًا.
    """
    if isinstance(as_of_date, str):
        as_of_date = datetime.date.fromisoformat(as_of_date)
    account = insurance_receivable_account(company)
    totals = JournalLine.objects.filter(
        entry__company=company,
        account=account,
        entry__entry_date__lte=as_of_date,
        entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    balance = (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))
    return _money(balance)


def claims_provision_balance(company) -> Decimal:
    """رصيد المخصص القائم: دائن 2150 (أو حسابه المربوط) ناقص مدينه."""
    from accounting.services import accounting_settings

    settings_row = accounting_settings(company)
    account = settings_row.medical_claims_provision_account or get_or_create_account(company, CLAIMS_PROVISION_CODE)
    totals = JournalLine.objects.filter(
        entry__company=company,
        account=account,
        entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    balance = (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))
    return _money(balance)


@transaction.atomic
def post_claims_provision(*, company, as_of_date=None, pct, notes="", actor=None) -> ClaimsProvision:
    """تقدير مخصص مطالبات التأمين: مدين 6490 / دائن 2150 بالفرق وحده.

    إعادة التقدير ترحّل الفرق بين المخصص المستهدف والقائم، فيمكن زيادة
    المخصص أو تخفيضه بتشغيل ثانٍ بنسبة أقل، ولا يتضاعف المخصص أبدًا.
    """
    from accounting.services import accounting_settings

    as_of_date = as_of_date or clock_today()
    if isinstance(as_of_date, str):
        as_of_date = datetime.date.fromisoformat(as_of_date)
    if as_of_date > clock_today():
        raise ValueError(f"تاريخ التقدير ({as_of_date}) في المستقبل — لا يُقدَّر مخصص لم يقع بعد.")
    pct = _money(pct)
    if pct < 0 or pct > 100:
        raise ValueError("نسبة المخصص يجب أن تكون بين 0 و 100.")
    basis = insurance_receivable_open(company, as_of_date)
    target = _money(max(basis, Decimal("0")) * pct / Decimal("100"))
    current = claims_provision_balance(company)
    delta = _money(target - current)
    settings_row = accounting_settings(company)
    provision_account = settings_row.medical_claims_provision_account or get_or_create_account(
        company, CLAIMS_PROVISION_CODE
    )
    if provision_account.company_id != company.pk:
        raise ValueError("حساب المخصص المربوط يتبع شركة أخرى — صحّح الربط.")
    expense_account = get_or_create_account(company, CLAIMS_PROVISION_EXPENSE_CODE)
    entry = None
    if delta != 0:
        lines = []
        if delta > 0:
            lines = [
                {"account": expense_account, "debit": delta, "credit": Decimal("0")},
                {"account": provision_account, "debit": Decimal("0"), "credit": delta},
            ]
        else:
            amount = _money(-delta)
            lines = [
                {"account": provision_account, "debit": amount, "credit": Decimal("0")},
                {"account": expense_account, "debit": Decimal("0"), "credit": amount},
            ]
        entry = post_journal(
            company=company,
            entry_date=as_of_date,
            description=f"مخصص مطالبات تأمين {pct}% من {basis} بتاريخ {as_of_date}",
            lines=lines,
            source_type="claims_provision",
            source_id=str(as_of_date),
            created_by=actor,
        )
    # تقدير واحد لكل تاريخ: إعادة التقدير في نفس اليوم تُحدِّث الوثيقة
    # بآخر أساس ونسبة وفرق مرحّل، والقيود السابقة تبقى في الدفاتر بلا
    # تكرار وثيقة لنفس اليوم.
    provision, _created = ClaimsProvision.objects.update_or_create(
        company=company,
        as_of_date=as_of_date,
        defaults={
            "basis_amount": basis,
            "pct": pct,
            "target_amount": target,
            "posted_amount": delta,
            "journal_entry": entry,
            "notes": notes,
            "created_by": actor,
        },
    )
    log_action(
        user=actor,
        company=company,
        action="provision",
        resource_type="claims_provision",
        object_id=provision.pk,
        label=str(as_of_date),
        details={
            "basis": str(basis),
            "pct": str(pct),
            "target": str(target),
            "posted": str(delta),
            "entry": entry.pk if entry is not None else None,
        },
    )
    return provision
