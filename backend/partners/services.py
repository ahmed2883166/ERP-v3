"""خدمة الشركاء: إنشاء عميل/مورّد مع ترحيل رصيده الافتتاحي إن وُجد."""

import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounting.services import customer_control_account, post_journal, supplier_control_account, opening_equity_account
from audit.decorators import audited
from audit.services import log_action
from core.models import Company

from .audit_trail import CUSTOMER_AUDIT_FIELDS, SUPPLIER_AUDIT_FIELDS, opening_balance_created
from .models import Customer, Supplier
from core.clock import today as clock_today

# شروط السداد الافتراضية لأي شركة جديدة: نقدي + آجل 7/15/30/60 يومًا.
DEFAULT_PAYMENT_TERMS = [
    ("نقدي", 0, True),
    ("آجل 7 أيام", 7, False),
    ("آجل 15 يومًا", 15, False),
    ("آجل 30 يومًا", 30, False),
    ("آجل 60 يومًا", 60, False),
]


def ensure_default_payment_terms(company: Company):
    """إنشاء شروط السداد الافتراضية للشركة إن لم توجد (آمن عند التكرار).

    القفل على صف الشركة داخل معاملة يجعل الإنشاء مرة واحدة: طلبان
    متزامنان كانا يرميان IntegrityError على قيد الافتراضي الفريد (500)،
    وفشل جزئي كان يترك الشركة بلا شرط افتراضي إطلاقًا.
    """
    from .models import PaymentTerm

    with transaction.atomic():
        Company.objects.select_for_update().filter(pk=company.pk).first()
        existing = PaymentTerm.objects.filter(company=company)
        if existing.exists():
            return list(existing)
        created = []
        for name, days, is_default in DEFAULT_PAYMENT_TERMS:
            created.append(PaymentTerm.objects.create(company=company, name=name, days=days, is_default=is_default))
        return created


def default_payment_term(company: Company):
    """شرط السداد الافتراضي للشركة (ينشئ الافتراضيات عند الحاجة)."""
    from .models import PaymentTerm

    term = PaymentTerm.objects.filter(company=company, is_default=True).first()
    if term is None:
        ensure_default_payment_terms(company)
        term = PaymentTerm.objects.filter(company=company, is_default=True).first()
    return term


DEFAULT_TERMS_DAYS = 30


def company_default_terms_days(company):
    """مهلة السداد الافتراضية للشركة بالأيام — 30 يومًا إن لم تُضبط."""
    if company is None:
        return DEFAULT_TERMS_DAYS
    from accounting.models import AccountingSettings

    days = (
        AccountingSettings.objects.filter(company=company).values_list("default_payment_terms_days", flat=True).first()
    )
    return DEFAULT_TERMS_DAYS if days is None else int(days)


def due_date_for(partner, invoice_date):
    """تاريخ استحقاق فاتورة: تاريخها + أيام شرط سداد الشريك.

    الشريك بلا شرط محفوظ يأخذ الافتراضي؛ وإن لم يوجد افتراضي فاليوم نفسه.
    """
    if invoice_date is None:
        invoice_date = clock_today()
    if partner is None:
        # بلا شريك لا مهلة: تاريخ الاستحقاق هو تاريخ الفاتورة.
        return invoice_date
    # مهلة صريحة على العميل/المورّد تسبق شرط السداد والافتراضي العام.
    own_days = getattr(partner, "payment_terms_days", None)
    if own_days is not None:
        return invoice_date + datetime.timedelta(days=int(own_days))
    term = getattr(partner, "payment_term", None)
    if term is not None and partner is not None and term.company_id != partner.company_id:
        # شرط تابع لشركة أخرى (بيانات قديمة/خاطئة) لا يُستخدم.
        term = None
    if term is not None:
        return invoice_date + datetime.timedelta(days=term.days)
    # لا شرط محفوظ على الشريك: مهلة الشركة الافتراضية بالأيام (30 ما لم تُغيَّر).
    return invoice_date + datetime.timedelta(days=company_default_terms_days(getattr(partner, "company", None)))


def customer_discount_amount(customer, subtotal: Decimal) -> Decimal:
    """خصم العميل التلقائي من إجمالي قبل الضريبة: النسبة أولًا، وإلا الثابت.

    يُقاس بالمبلغ الثابت عند الإجمالي (لا يتجاوزه أبدًا).
    """
    subtotal = Decimal(str(subtotal or "0"))
    if subtotal <= 0 or customer is None:
        return Decimal("0")
    percent = customer.discount_percent or Decimal("0")
    if percent > 0:
        return (subtotal * percent / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    fixed = customer.discount_fixed or Decimal("0")
    return min(fixed, subtotal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _validate_payment_term_company(company, fields):
    term = fields.get("payment_term")
    if term is not None and term.company_id != company.pk:
        raise ValueError("شرط السداد تابع لشركة أخرى.")


def _opening_entry_date(company, opening_date):
    """تاريخ قيد الرصيد الافتتاحي: يُمرَّر صراحةً وإلا اليوم.

    الرصيد الافتتاحي كان يُرحَّل دائمًا بتاريخ اليوم (M-001)، فعميل قديم له
    رصيد منذ بداية السنة يظهر في الدفاتر بتاريخ فتح الملف: تقارير الأعمار
    والحركة تحمّل الرصيد على شهر خاطئ. الآن يُقبل تاريخ صريح (لا مستقبلي،
    وداخل فترة محاسبية مفتوحة) ويُستخدم تاريخًا لقيد الافتتاحي.
    """
    if opening_date in (None, ""):
        # سيارات ٦: رصيد افتتاحي غير صفري بلا تاريخ كان يقع بتاريخ اليوم
        # فيظهر رصيد منذ بداية السنة بتاريخ فتح الملف. الافتراضي أول
        # السنة المالية الحالية، وبلا سنة مالية يُطلب التاريخ صراحة.
        from core.models import FiscalYear

        fy = (
            FiscalYear.objects.filter(company=company, start_date__lte=clock_today(), end_date__gte=clock_today())
            .order_by("-start_date")
            .first()
        )
        if fy is None:
            raise ValueError("تاريخ الرصيد الافتتاحي إلزامي عند رصيد غير صفري — أدخل تاريخ نشأة الرصيد.")
        opening_date = fy.start_date
    if isinstance(opening_date, datetime.datetime):
        day = opening_date.date()
    elif isinstance(opening_date, datetime.date):
        day = opening_date
    elif isinstance(opening_date, str) and opening_date.strip():
        try:
            day = datetime.date.fromisoformat(opening_date.strip()[:10])
        except ValueError as exc:
            raise ValueError("تاريخ الرصيد الافتتاحي غير صحيح.") from exc
    else:
        raise ValueError("تاريخ الرصيد الافتتاحي غير صحيح.")
    if day > clock_today():
        raise ValueError("تاريخ الرصيد الافتتاحي لا يمكن أن يكون في المستقبل.")
    from accounting.services import period_open_for

    if not period_open_for(company, day):
        raise ValueError(f"تاريخ الرصيد الافتتاحي ({day}) خارج فترة محاسبية مفتوحة — اختر تاريخًا داخل فترة مفتوحة.")
    return day


def _explicit_opening_date(company, opening_date):
    """(التاريخ، صريح؟) — بند ٢٣: التمييز يُحفظ على الشريك.

    تاريخ القيد وحده لا يكفي: الافتراضي هو أول السنة المالية، فافتتاحي
    صريح بتاريخ ١ يناير كان يُقرأ افتراضيًا في تقرير الأعمار ويُستبدل
    بتاريخ إنشاء الملف فيسقط الرصيد من كل السنوات السابقة لإنشاء الملف.
    """
    explicit = opening_date not in (None, "")
    return _opening_entry_date(company, opening_date), explicit


@transaction.atomic
@audited(
    action="create",
    resource_type="customer",
    document=Customer,
    fields=CUSTOMER_AUDIT_FIELDS,
    log_document="result",
    label_field="name",
    details=opening_balance_created,
)
def create_customer_with_opening(*, company: Company, name, opening_balance=Decimal("0"), opening_date=None, **fields):
    """عميل + قيد افتتاحي: مدين العملاء (1100) / دائن رصيد افتتاحي (3100)."""
    from .models import Customer

    _validate_payment_term_company(company, fields)
    # الرقم القومي عمود NOT NULL بلا default في القاعدة (blank=True يعني
    # «الشاشة تقبل فراغًا» لا «القاعدة تقبل NULL»). مسار الشاشة يمرّر ""
    # دائمًا، لكن مستوردًا أو سكربتًا يمرّر None صراحةً كان يرمي
    # `null value in column "national_id"` بلا رسالة مفهومة. نُطبّع هنا
    # مرة واحدة بدل ما نترك كل مستدعٍ يتذكّرها.
    if "national_id" in fields and fields["national_id"] is None:
        fields["national_id"] = ""
    opening = Decimal(str(opening_balance or "0"))
    opening_day = explicit = None
    if opening != 0:
        opening_day, explicit = _explicit_opening_date(company, opening_date)
    customer = Customer.objects.create(
        company=company,
        name=name,
        opening_balance=opening_balance,
        opening_date=opening_day if explicit else None,
        **fields,
    )
    if opening != 0:
        # رصيد دائن (سالب: دفعة مقدمة/مستحق رد للعميل) يقلب الجانبين
        # بدل مبلغ سالب يرفضه post_journal.
        magnitude = abs(opening)
        lines = (
            [
                {"account": customer_control_account(company), "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_equity_account(company), "debit": Decimal("0"), "credit": magnitude},
            ]
            if opening > 0
            else [
                {"account": opening_equity_account(company), "debit": magnitude, "credit": Decimal("0")},
                {"account": customer_control_account(company), "debit": Decimal("0"), "credit": magnitude},
            ]
        )
        post_journal(
            company=company,
            entry_date=opening_day,
            description=f"رصيد افتتاحي — عميل {name}",
            lines=lines,
            source_type="customer_opening",
            source_id=str(customer.pk),
        )
    return customer


@transaction.atomic
@audited(
    action="create",
    resource_type="supplier",
    document=Supplier,
    fields=SUPPLIER_AUDIT_FIELDS,
    log_document="result",
    label_field="name",
    details=opening_balance_created,
)
def create_supplier_with_opening(*, company: Company, name, opening_balance=Decimal("0"), opening_date=None, **fields):
    """مورّد + قيد افتتاحي: مدين رصيد افتتاحي (3100) / دائن الموردون (2000)."""
    from .models import Supplier

    _validate_payment_term_company(company, fields)
    opening = Decimal(str(opening_balance or "0"))
    opening_day = explicit = None
    if opening != 0:
        opening_day, explicit = _explicit_opening_date(company, opening_date)
    supplier = Supplier.objects.create(
        company=company,
        name=name,
        opening_balance=opening_balance,
        opening_date=opening_day if explicit else None,
        **fields,
    )
    if opening != 0:
        # رصيد مدين (سالب: دفعة مقدمة للمورّد) يقلب الجانبين.
        magnitude = abs(opening)
        lines = (
            [
                {"account": opening_equity_account(company), "debit": magnitude, "credit": Decimal("0")},
                {"account": supplier_control_account(company), "debit": Decimal("0"), "credit": magnitude},
            ]
            if opening > 0
            else [
                {"account": supplier_control_account(company), "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_equity_account(company), "debit": Decimal("0"), "credit": magnitude},
            ]
        )
        post_journal(
            company=company,
            entry_date=opening_day,
            description=f"رصيد افتتاحي — مورّد {name}",
            lines=lines,
            source_type="supplier_opening",
            source_id=str(supplier.pk),
        )
    return supplier


# ------------------------------------------------- تعديل الرصيد الافتتاحي
# الرصيد الافتتاحي للقراءة فقط بعد الإنشاء (انظر serializers.py) — أي
# تعديل لاحق يمرّ من هنا فقط، بقيد فرق (دائن/مدين 1100 أو 2000 مقابل
# 3100) وسبب محفوظ في سجل التدقيق، فلا ينفصل دفتر الشريك عن الأستاذ
# العام أبدًا.
def _parse_new_opening_balance(value) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("الرصيد الافتتاحي الجديد مطلوب.")
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise ValueError("قيمة الرصيد الافتتاحي الجديد غير صحيحة.") from exc
    # Decimal يقبل NaN وInfinity — وكلاهما يفجّر الحساب لاحقًا بـ500.
    if not parsed.is_finite():
        raise ValueError("قيمة الرصيد الافتتاحي الجديد غير صحيحة.")
    return parsed


@transaction.atomic
def _adjust_opening_balance(*, partner, kind: str, new_opening_balance, reason, actor=None, entry_date=None):
    """قلب تعديل الرصيد الافتتاحي — مشترك بين العميل والمورّد.

    kind: "customer" (حساب 1100) أو "supplier" (حساب 2000).
    """
    from .models import Customer, Supplier

    model = Customer if kind == "customer" else Supplier
    resource_type = "customer" if kind == "customer" else "supplier"
    partner_label = "عميل" if kind == "customer" else "مورّد"
    locked = model.objects.select_for_update().get(pk=partner.pk)
    new_balance = _parse_new_opening_balance(new_opening_balance)
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب تعديل الرصيد الافتتاحي مطلوب — يُحفظ في سجل التدقيق.")
    old_balance = Decimal(str(locked.opening_balance or "0"))
    diff = (new_balance - old_balance).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if diff == 0:
        raise ValueError("الرصيد الافتتاحي الجديد يساوي الحالي — لا يوجد فرق لتعديله.")
    # نفس مسار الإنشاء: الحساب يُقرأ من الدليل (get_account) ولا يُنشأ
    # هنا بمسار مختلف — وإلا اختلف تصنيف الحساب بين المسارين.
    gl_account = (
        customer_control_account(locked.company) if kind == "customer" else supplier_control_account(locked.company)
    )
    opening_account = opening_equity_account(locked.company)
    magnitude = abs(diff)
    if kind == "customer":
        # زيادة الرصيد: مدين 1100 / دائن 3100 — نقصه: العكس.
        lines = (
            [
                {"account": gl_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_account, "debit": Decimal("0"), "credit": magnitude},
            ]
            if diff > 0
            else [
                {"account": opening_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": gl_account, "debit": Decimal("0"), "credit": magnitude},
            ]
        )
    else:
        # زيادة الرصيد: مدين 3100 / دائن 2000 — نقصه: العكس.
        lines = (
            [
                {"account": opening_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": gl_account, "debit": Decimal("0"), "credit": magnitude},
            ]
            if diff > 0
            else [
                {"account": gl_account, "debit": magnitude, "credit": Decimal("0")},
                {"account": opening_account, "debit": Decimal("0"), "credit": magnitude},
            ]
        )
    journal = post_journal(
        company=locked.company,
        entry_date=entry_date or clock_today(),
        description=f"تعديل رصيد افتتاحي — {partner_label} {locked.name}: {old_balance} ← {new_balance} — {reason}",
        lines=lines,
        source_type=f"{resource_type}_opening_adjustment",
        source_id=str(locked.pk),
        created_by=actor,
    )
    locked.opening_balance = new_balance
    locked.save(update_fields=["opening_balance"])
    log_action(
        user=actor,
        company=locked.company,
        action="update",
        resource_type=resource_type,
        object_id=locked.pk,
        label=locked.name,
        details={
            "old_opening_balance": str(old_balance),
            "new_opening_balance": str(new_balance),
            "difference": str(diff),
            "reason": reason,
            "journal": journal.number,
        },
    )
    return locked


@transaction.atomic
def adjust_customer_opening_balance(*, customer, new_opening_balance, reason, actor=None):
    """تعديل الرصيد الافتتاحي لعميل بقيد فرق على 1100 مقابل 3100."""
    return _adjust_opening_balance(
        partner=customer,
        kind="customer",
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
    )


@transaction.atomic
def adjust_supplier_opening_balance(*, supplier, new_opening_balance, reason, actor=None):
    """تعديل الرصيد الافتتاحي لمورّد بقيد فرق على 2000 مقابل 3100."""
    return _adjust_opening_balance(
        partner=supplier,
        kind="supplier",
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
    )


@transaction.atomic
def set_opening_balance(*, partner, kind: str, new_opening_balance, reason, entry_date=None, actor=None):
    """رصيد افتتاحي لشريك من مسار غير شاشة الشركاء (استيراد Excel) بتاريخ محدد.

    نفس مسار التعديل اليدوي بالحرف (`_adjust_opening_balance`): قيد فرق على
    1100/2000 مقابل 3100 مع سبب محفوظ في سجل التدقيق — فلا ينفصل دفتر
    الشريك عن الأستاذ العام لأن المبلغ جاء من ملف.
    """
    return _adjust_opening_balance(
        partner=partner,
        kind=kind,
        new_opening_balance=new_opening_balance,
        reason=reason,
        actor=actor,
        entry_date=entry_date,
    )


# ---------------------------------------------------------------------------
# دمج طرف مكرر (ه١٤ — قرار أحمد ٢٩/١٢/٢٠٢٦)
# ---------------------------------------------------------------------------
# قواعد القرار:
#   * الدمج فقط لما يكون الاتنين نفس الطرف فعلًا — تعارض في البيانات الأساسية
#     (رقم ضريبي أو هاتف مختلف) يوقف الدمج ويطلب تأكيدًا صريحًا.
#   * المستندات والقيود والأرصدة تنتقل للطرف الأساسي.
#   * المكرر لا يُحذف: يُقفل ويُعلَّم «مدمج في …» فيبقى أثر الدمج مقروءًا.
#   * كل خطوة تُسجَّل في التدقيق.
MERGE_CONFLICT_FIELDS = ("tax_number", "phone")


def merge_preview(primary, duplicate):
    """ما الذي سيتنقل في الدمج — بلا أي كتابة (ه١٤).

    الشاشة تعرض هذا قبل التنفيذ: عدد المستندات لكل موديل، والأرصدة
    الافتتاحية الثلاثة (الأساسي · المكرر · المجموع)، وعدد جهات الاتصال،
    والتعارضات في البيانات الأساسية التي تحتاج تأكيدًا صريحًا.
    """
    from django.apps import apps as django_apps

    model = type(primary)
    if type(duplicate) is not model:
        raise ValidationError("لا يمكن دمج عميل في مورّد أو العكس.")
    if primary.pk == duplicate.pk:
        raise ValidationError("لا يمكن دمج الطرف في نفسه.")
    if primary.company_id != duplicate.company_id:
        raise ValidationError("الطرفان من شركتين مختلفتين — الدمج بين شركتين ممنوع.")
    if duplicate.merged_into_id is not None:
        raise ValidationError(f"«{duplicate.name}» مدمج بالفعل في «{duplicate.merged_into.name}» — لا يُدمج مرتين.")
    conflicts = []
    for field_name in MERGE_CONFLICT_FIELDS:
        left = (getattr(primary, field_name, "") or "").strip()
        right = (getattr(duplicate, field_name, "") or "").strip()
        if left and right and left != right:
            label = model._meta.get_field(field_name).verbose_name
            conflicts.append(f"{label}: «{left}» مقابل «{right}»")
    moved = {}
    for candidate in django_apps.get_models():
        if candidate is model:
            continue
        for field in candidate._meta.fields:
            if field.related_model is not model or getattr(field, "many_to_many", False):
                continue
            count = candidate.objects.filter(**{field.name: duplicate}).count()
            if count:
                key = f"{candidate._meta.label}.{field.name}"
                moved[key] = moved.get(key, 0) + count
    contacts = 0
    for candidate in django_apps.get_models():
        if candidate._meta.model_name == "partnercontact":
            field = "customer" if model._meta.model_name == "customer" else "supplier"
            contacts = candidate.objects.filter(**{field: duplicate}).count()
    balances = None
    if hasattr(primary, "opening_balance"):
        left = primary.opening_balance or Decimal("0")
        right = duplicate.opening_balance or Decimal("0")
        balances = {
            "primary": str(left),
            "duplicate": str(right),
            "total": str(left + right),
        }
    return {
        "primary_id": primary.pk,
        "primary_name": primary.name,
        "duplicate_id": duplicate.pk,
        "duplicate_name": duplicate.name,
        "moved": moved,
        "contacts": contacts,
        "balances": balances,
        "conflicts": conflicts,
        "needs_confirmation": bool(conflicts),
    }


def merge_parties(primary, duplicate, *, actor=None, confirm_conflict=False):
    """دمج طرف مكرر في الأساسي — عميل أو مورّد.

    يعيد ملخصًا: عدد الصفوف المنقولة لكل موديل، والرصيد المجموع، والتعارضات
    التي احتاجت تأكيدًا. يرفض الدمج بدل أن يخمّن حين تتعارض البيانات الأساسية.
    """
    from django.apps import apps as django_apps

    from audit.services import log_action as _log

    model = type(primary)
    if type(duplicate) is not model:
        raise ValidationError("لا يمكن دمج عميل في مورّد أو العكس.")
    if primary.pk == duplicate.pk:
        raise ValidationError("لا يمكن دمج الطرف في نفسه.")
    if primary.company_id != duplicate.company_id:
        raise ValidationError("الطرفان من شركتين مختلفتين — الدمج بين شركتين ممنوع.")
    if duplicate.merged_into_id is not None:
        raise ValidationError(f"«{duplicate.name}» مدمج بالفعل في «{duplicate.merged_into.name}» — لا يُدمج مرتين.")
    conflicts = []
    for field_name in MERGE_CONFLICT_FIELDS:
        left = (getattr(primary, field_name, "") or "").strip()
        right = (getattr(duplicate, field_name, "") or "").strip()
        if left and right and left != right:
            label = model._meta.get_field(field_name).verbose_name
            conflicts.append(f"{label}: «{left}» مقابل «{right}»")
    if conflicts and not confirm_conflict:
        raise ValidationError(
            "الطرفان مختلفان في بيانات أساسية ("
            + "؛ ".join(conflicts)
            + ") — لو متأكد إنهما نفس الطرف أعد الدمج بتأكيد صريح."
        )

    moved = {}
    skipped = []
    with transaction.atomic():
        for candidate in django_apps.get_models():
            if candidate is model:
                # الحقل الذاتي (merged_into) لا يُنقل: هو أثر الدمج نفسه.
                continue
            for field in candidate._meta.fields:
                if field.related_model is not model:
                    continue
                if getattr(field, "many_to_many", False):
                    continue
                try:
                    count = candidate.objects.filter(**{field.name: duplicate}).update(**{field.name: primary})
                except Exception as exc:  # قيد تفرّد يمنع النقل — يُبلَّغ ولا يُبتلع
                    skipped.append(f"{candidate._meta.verbose_name}: {field.name} ({exc})")
                    continue
                if count:
                    key = f"{candidate._meta.label}.{field.name}"
                    moved[key] = moved.get(key, 0) + count
        # الأرصدة الافتتاحية تتجمع على الأساسي.
        if hasattr(primary, "opening_balance"):
            total = (primary.opening_balance or Decimal("0")) + (duplicate.opening_balance or Decimal("0"))
            primary.opening_balance = total
            primary.save(update_fields=["opening_balance"])
        duplicate.is_active = False
        duplicate.merged_into = primary
        duplicate.merged_at = timezone.now()
        duplicate.save(
            update_fields=["is_active", "merged_into", "merged_at", "name"]
            if False
            else ["is_active", "merged_into", "merged_at"]
        )
        _log(
            user=actor,
            company=primary.company,
            action="merge",
            resource_type=model._meta.model_name,
            object_id=primary.pk,
            label=f"دمج {model._meta.verbose_name}: {duplicate.name} في {primary.name}",
            details={
                "event": "party_merged",
                "primary_id": primary.pk,
                "duplicate_id": duplicate.pk,
                "duplicate_name": duplicate.name,
                "moved": moved,
                "skipped": skipped,
                "conflicts_confirmed": conflicts,
            },
        )
    return {
        "primary_id": primary.pk,
        "duplicate_id": duplicate.pk,
        "moved": moved,
        "skipped": skipped,
        "confirmed_conflicts": conflicts,
    }
