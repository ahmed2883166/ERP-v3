"""خدمات الشيكات: التسجيل (بلا قيد) → الاستحقاق → التحصيل/الصرف
(القيد الوحيد) → الارتداد (عكس القيد) أو الإلغاء.

التحصيل يعيد استخدام خدمات التحصيل/الدفع القائمة حتى يبقى كل شيء
متسقًا في النظام:
- شيك وارد محصَّل = إيصال تحصيل من العميل (مدين البنك / دائن 1100)،
  فينخفض المستحق على العميل وتتحدث حالة سداد فواتيره.
- شيك صادر مصروف = دفعة لمورّد (مدين 2000 / دائن البنك)،
  فينخفض المستحق للمورّد.
حارسا التحصيل والدفع يرفضان المبلغ الزائد عن المستحق — فشيك وارد
لا يُحصَّل إلا وفي مقابله دين قائم (فاتورة أو رصيد افتتاحي)، وشيك
مقدم (دفعة مقدمة بلا دين) يُرفَض تحصيله حتى تُسجَّل الفاتورة أولًا.

الارتداد بعد التحصيل: يُعكَس قيد التحصيل/الصرف (reverse_journal)،
ويُحذَف إيصال التحصيل/دفعة المورّد المرتبطة (فالمستحق يعود كما كان)،
ويُعكَس أثر الرصيد الحالي لحساب الخزينة يدويًا — لأن reverse_journal
لا يمسّ current_balance (لا يمسّه إلا post_treasury_transaction).
الشيك نفسه + سجل التدقيق يحفظان الأثر كاملًا — لا شطب صامت.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounting.services import reverse_journal
from audit.services import log_action
from core.permissions import assert_treasury_in_branch
from treasury.models import TreasuryAccount

from .models import Cheque

ZERO = Decimal("0")


def _resolve_branch(company, user):
    """فرع إيصال التحصيل/دفعة المورّد: فرع المستخدم، وإلا الفرع الرئيسي."""
    branch = getattr(user, "branch", None) if user is not None else None
    if branch is not None:
        return branch
    return company.branches.filter(is_main=True).first()


def _require_bank_account(account):
    if account is None:
        raise ValueError("حدّد حساب البنك للتحصيل/الصرف.")
    if account.kind != TreasuryAccount.Kind.BANK:
        raise ValueError("حساب التحصيل/الصرف يجب أن يكون حساب بنك.")


@transaction.atomic
def create_cheque(
    *,
    company,
    kind,
    cheque_number,
    bank_name,
    amount,
    issue_date,
    due_date,
    customer=None,
    supplier=None,
    related_invoice_id=None,
    related_invoice_number="",
    treasury_account=None,
    notes="",
    branch=None,
    created_by=None,
):
    """تسجيل شيك جديد — بلا أي قيد محاسبي (وعد فقط)."""
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("مبلغ الشيك يجب أن يكون أكبر من صفر.")
    if not cheque_number:
        raise ValueError("رقم الشيك مطلوب.")
    if not bank_name:
        raise ValueError("اسم البنك مطلوب.")
    # تواريخ الواجهة تصل نصًا — نحوّلها إلى date قبل الحفظ حتى تبقى
    # خصائص النموذج (مثل is_overdue) صحيحة على النسخة في الذاكرة.
    from django.utils.dateparse import parse_date

    if isinstance(issue_date, str):
        issue_date = parse_date(issue_date)
    if isinstance(due_date, str):
        due_date = parse_date(due_date)
    if issue_date is None or due_date is None:
        raise ValueError("تاريخ الإصدار وتاريخ الاستحقاق مطلوبان بصيغة صحيحة.")
    if due_date < issue_date:
        raise ValueError("تاريخ الاستحقاق لا يمكن أن يكون قبل تاريخ الإصدار.")
    if kind == Cheque.Kind.RECEIVED:
        if customer is None:
            raise ValueError("الشيك الوارد يحتاج عميلًا.")
        if supplier is not None:
            raise ValueError("الشيك الوارد لا يرتبط بمورّد.")
        if customer.company_id != company.pk:
            raise ValueError("العميل لا ينتمي إلى هذه الشركة.")
    elif kind == Cheque.Kind.ISSUED:
        if supplier is None:
            raise ValueError("الشيك الصادر يحتاج مورّدًا.")
        if customer is not None:
            raise ValueError("الشيك الصادر لا يرتبط بعميل.")
        if supplier.company_id != company.pk:
            raise ValueError("المورّد لا ينتمي إلى هذه الشركة.")
    else:
        raise ValueError("نوع الشيك غير صحيح.")
    if treasury_account is not None:
        _require_bank_account(treasury_account)
        if treasury_account.company_id != company.pk:
            raise ValueError("حساب البنك لا ينتمي إلى هذه الشركة.")
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    if Cheque.objects.filter(
        company=company,
        kind=kind,
        cheque_number=cheque_number,
    ).exists():
        raise ValueError("رقم الشيك مكرر لنفس النوع في هذه الشركة.")
    if related_invoice_id is not None:
        _validate_invoice_link(kind, related_invoice_id, company=company)
    cheque = Cheque.objects.create(
        company=company,
        kind=kind,
        cheque_number=cheque_number,
        bank_name=bank_name,
        amount=amount,
        issue_date=issue_date,
        due_date=due_date,
        customer=customer,
        supplier=supplier,
        related_invoice_id=related_invoice_id,
        related_invoice_number=related_invoice_number or "",
        treasury_account=treasury_account,
        notes=notes or "",
        branch=branch,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque_number} — {amount}",
        details={
            "kind": kind,
            "partner": cheque.partner_name,
            "due_date": str(due_date),
        },
    )
    return cheque


def _validate_invoice_link(kind, invoice_id, *, company):
    """الفاتورة المرتبطة موجودة وفي الشركة نفسها (استيراد كسول حتى لا
    يرتبط موديول النواة بموديولات النشاط عند التحميل)."""
    if kind == Cheque.Kind.RECEIVED:
        from retail.models import SalesInvoice

        exists = SalesInvoice.objects.filter(pk=invoice_id, company=company).exists()
    else:
        from purchasing.models import PurchaseInvoice

        exists = PurchaseInvoice.objects.filter(pk=invoice_id, company=company).exists()
    if not exists:
        raise ValueError("الفاتورة المرتبطة غير موجودة.")


def refresh_due_cheques(company):
    """نقل الشيكات بانتظار الاستحقاق التي بلغت تاريخ استحقاقها إلى
    حالة «مستحق». يُستدعى عند عرض القوائم — لا تحصيل تلقائي أبدًا."""
    today = timezone.localdate()
    return Cheque.objects.filter(
        company=company,
        status=Cheque.Status.PENDING,
        due_date__lte=today,
    ).update(status=Cheque.Status.DUE)


@transaction.atomic
def clear_cheque(
    cheque,
    *,
    user=None,
    treasury_account=None,
    clear_date=None,
    allocations=None,
    confirm_negative_treasury=None,
    active_branch=None,
):
    """تحصيل شيك وارد / صرف شيك صادر — الإجراء الوحيد الذي يرحّل قيدًا.

    وارد: إيصال تحصيل (مدين البنك / دائن 1100).
    صادر: دفعة مورّد (مدين 2000 / دائن البنك).
    لا تحصيل تلقائي: يُستدعى صراحةً من المستخدم فقط.
    allocations اختياري: [{invoice, amount}] — تخصيص مخزَّن على
    فواتير محددة من الشيك (يُمرَّر للإيصال/الدفعة)؛ ويُضبط
    related_invoice_id على أول فاتورة للعرض.
    """
    # قفل صف الشيك أولًا: طلبا تحصيل متزامنان يتسلسلان والثاني يرى
    # الحالة CLEARED فيُرفض — بلا القفل كان كلاهما يقرأ PENDING
    # ويرحّل قيد تحصيل مستقل. القفل على الصف نفسه ثم تحديث الكائن
    # الممرَّر (لا استبداله) حتى يرى المتصل الحالة والقيد الجديدين.
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE):
        raise ValueError(f"لا يمكن تحصيل/صرف شيك حالته {cheque.get_status_display()}.")
    account = treasury_account or cheque.treasury_account
    _require_bank_account(account)
    if account.company_id != cheque.company_id:
        raise ValueError("حساب البنك لا ينتمي إلى هذه الشركة.")
    # فرع حساب البنك يُفحص دائمًا — حتى الحساب المحفوظ مسبقًا على الشيك،
    # لا الحساب المرسل في الطلب فقط: بلا هذا الفحص كان مستخدم فرع
    # يحصّل/يصرف على حساب فرع آخر بمجرد أنه كان محفوظًا على الشيك.
    assert_treasury_in_branch(account, active_branch)
    if active_branch is not None and cheque.branch_id is not None and cheque.branch_id != active_branch.pk:
        raise ValueError("الشيك تابع لفرع آخر خارج نطاقك.")
    clear_date = clear_date or timezone.localdate()
    if isinstance(clear_date, str):
        from django.utils.dateparse import parse_date

        try:
            parsed = parse_date(clear_date)
        except ValueError:
            parsed = None
        if parsed is None:
            raise ValueError(f"تاريخ التحصيل/الصرف غير صالح: {clear_date} — أدخل تاريخًا صحيحًا بصيغة YYYY-MM-DD.")
        clear_date = parsed
    branch = _resolve_branch(cheque.company, user)
    if branch is None:
        raise ValueError("لا يوجد فرع لإتمام التحصيل/الصرف.")
    if cheque.kind == Cheque.Kind.RECEIVED:
        from retail.services import create_customer_receipt

        receipt = create_customer_receipt(
            company=cheque.company,
            branch=branch,
            customer=cheque.customer,
            treasury_account=account,
            amount=cheque.amount,
            receipt_date=clear_date,
            notes=f"تحصيل شيك رقم {cheque.cheque_number} — {cheque.bank_name}",
            allocations=allocations,
            created_by=user,
            confirm_negative_treasury=confirm_negative_treasury,
        )
        cheque.clearance_receipt_id = receipt.pk
        cheque.journal_entry = receipt.treasury_transaction.journal_entry
    else:
        from purchasing.services import create_supplier_payment

        payment = create_supplier_payment(
            company=cheque.company,
            branch=branch,
            supplier=cheque.supplier,
            treasury_account=account,
            payment_date=clear_date,
            amount=cheque.amount,
            notes=f"صرف شيك رقم {cheque.cheque_number} — {cheque.bank_name}",
            user=user,
            allocations=allocations,
            confirm_negative_treasury=confirm_negative_treasury,
        )
        cheque.clearance_payment_id = payment.pk
        cheque.journal_entry = payment.treasury_transaction.journal_entry
    if allocations:
        first = allocations[0]
        first_id = first.get("invoice") or first.get("invoice_id")
        cheque.related_invoice_id = first_id
        if cheque.kind == Cheque.Kind.RECEIVED:
            from retail.models import SalesInvoice

            inv = SalesInvoice.objects.filter(pk=first_id).first()
        else:
            from purchasing.models import PurchaseInvoice

            inv = PurchaseInvoice.objects.filter(pk=first_id).first()
        if inv is not None:
            cheque.related_invoice_number = inv.number
    cheque.treasury_account = account
    cheque.status = Cheque.Status.CLEARED
    cheque.cleared_at = timezone.now()
    cheque.save(
        update_fields=[
            "treasury_account",
            "status",
            "cleared_at",
            "journal_entry",
            "clearance_receipt_id",
            "clearance_payment_id",
        ]
    )
    log_action(
        user=user,
        company=cheque.company,
        action="post",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "partner": cheque.partner_name,
            "journal_entry": cheque.journal_entry.number if cheque.journal_entry else None,
        },
    )
    return cheque


@transaction.atomic
def bounce_cheque(cheque, *, user=None):
    """ارتداد شيك.

    - لم يُحصَّل بعد (بانتظار/مستحق): يُعلَّم مرتدًا بلا أي قيد.
    - محصَّل بالفعل: يُعكَس قيد التحصيل/الصرف، ويُحذَف إيصال التحصيل
      أو دفعة المورّد المرتبطة (فيعود المستحق كما كان)، ويُعكَس أثر
      الرصيد الحالي لحساب البنك يدويًا. الشيك + سجل التدقيق يحفظان
      الأثر — الارتداد لا يشطب دينًا بصمت.
    """
    # قفل صف الشيك وإعادة قراءته قبل فحص الحالة (نمط clear_cheque):
    # ارتداد متزامن مع تحصيل/ارتداد آخر يتسلسل ويرى الحالة الجديدة.
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    if cheque.status in (Cheque.Status.PENDING, Cheque.Status.DUE):
        cheque.status = Cheque.Status.BOUNCED
        cheque.bounced_at = timezone.now()
        cheque.save(update_fields=["status", "bounced_at"])
        log_action(
            user=user,
            company=cheque.company,
            action="reverse",
            resource_type="cheque",
            object_id=cheque.pk,
            label=f"شيك {cheque.cheque_number} — {cheque.amount}",
            details={"kind": cheque.kind, "cleared": False},
        )
        return cheque
    if cheque.status != Cheque.Status.CLEARED:
        raise ValueError(f"لا يمكن ارتداد شيك حالته {cheque.get_status_display()}.")
    entry = cheque.journal_entry
    if entry is None:
        raise ValueError("الشيك المحصَّل بلا قيد تحصيل — راجع سجل التدقيق.")
    # reverse_journal يردّ رصيد حساب الخزينة التشغيلي في المعاملة
    # نفسها (قبض معكوس ينقصه، وصرف معكوس يزيده) — فلا تعديل يدوي
    # هنا حتى لا يُحدَّث الرصيد مرتين.
    reversal = reverse_journal(entry, created_by=user)
    # حذف إيصال التحصيل/دفعة المورّد حتى يعود المستحق كما كان.
    if cheque.kind == Cheque.Kind.RECEIVED and cheque.clearance_receipt_id:
        from retail.models import CustomerReceipt

        CustomerReceipt.objects.filter(
            pk=cheque.clearance_receipt_id,
            company=cheque.company,
        ).delete()
    if cheque.kind == Cheque.Kind.ISSUED and cheque.clearance_payment_id:
        from purchasing.models import SupplierPayment

        SupplierPayment.objects.filter(
            pk=cheque.clearance_payment_id,
            company=cheque.company,
        ).delete()
    cheque.status = Cheque.Status.BOUNCED
    cheque.bounced_at = timezone.now()
    cheque.reversal_entry = reversal
    cheque.clearance_receipt_id = None
    cheque.clearance_payment_id = None
    cheque.save(
        update_fields=[
            "status",
            "bounced_at",
            "reversal_entry",
            "clearance_receipt_id",
            "clearance_payment_id",
        ]
    )
    log_action(
        user=user,
        company=cheque.company,
        action="reverse",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "cleared": True,
            "reversed_entry": entry.number,
            "reversal_entry": reversal.number,
        },
    )
    return cheque


@transaction.atomic
def cancel_cheque(cheque, *, user=None):
    """إلغاء شيك بانتظار الاستحقاق أو مستحق — بلا أي قيد."""
    # قفل صف الشيك وإعادة قراءته قبل فحص الحالة (نمط clear_cheque).
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE):
        raise ValueError(f"لا يمكن إلغاء شيك حالته {cheque.get_status_display()}.")
    cheque.status = Cheque.Status.CANCELLED
    cheque.save(update_fields=["status"])
    log_action(
        user=user,
        company=cheque.company,
        action="reject",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={"kind": cheque.kind, "partner": cheque.partner_name},
    )
    return cheque


def due_cheques(company):
    """الشيكات المستحقة اليوم + المتأخرة (بعد تحديث حالة الاستحقاق)."""
    refresh_due_cheques(company)
    today = timezone.localdate()
    qs = Cheque.objects.filter(
        company=company,
        status=Cheque.Status.DUE,
    ).select_related("customer", "supplier", "treasury_account")
    return {
        "due_today": qs.filter(due_date=today),
        "overdue": qs.filter(due_date__lt=today),
        "due_soon": Cheque.objects.filter(
            company=company,
            status__in=(Cheque.Status.PENDING, Cheque.Status.DUE),
            due_date__gt=today,
            due_date__lte=today + datetime.timedelta(days=7),
        ).select_related("customer", "supplier", "treasury_account"),
    }
