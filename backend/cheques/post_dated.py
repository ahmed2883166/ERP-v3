"""بند 44: الشيك الصادر المؤجل بتاريخ مستقبلي — قيد عند الإصدار.

المشكلة: الشيك الصادر كان «وعدًا» بلا قيد حتى التحصيل، فشيك صادر بتاريخ
بعد شهر لا يظهر له أثر: ذمة المورد (2000) تبقى كأن الشيك لم يُحرَّر،
ورصيد البنك في الميزان أعلى من الحقيقي، ولا شيء تراه المطابقة البنكية.

الحل (قرار المراجعة):
- عند الإصدار: مدين 2000 المورد / دائن 2105 «شيكات صادرة مستحقة».
- عند التحصيل: مدين 2105 / دائن البنك.

التنفيذ يعيد استخدام المسارات القائمة بدل كتابة قيد يدوي:
- دفعة المورد تُرحَّل عند الإصدار (تُغلق الفواتير وتُخصَّص بالمنطق نفسه
  الذي كان يعمل عند التحصيل) — مدين 2000 / دائن البنك.
- ثم حركة خزينة قبض على الحساب الوسيط بنفس المبلغ — مدين البنك / دائن 2105.
  حصيلة الاثنين: مدين 2000 / دائن 2105، والبنك بلا أثر صافٍ.
- وعند التحصيل حركة خزينة صرف واحدة: مدين 2105 / دائن البنك.

بهذا تبقى التخصيصات والذمم على مسارها المعتاد (وتُعكس بالارتداد عبر
reverse_supplier_payment كما كان)، والحساب الوسيط يُقفل عند التحصيل.

مفتاح الشركة `post_dated_cheques_enabled`: مفعّل افتراضيًا للشركات الجديدة؛ الشركة الموجودة تحتفظ بقيمتها، والشيكات المسجلة قبل التفعيل لا تتغير (لا أثر رجعي): القيد
يُكتب عند الإنشاء فقط، ولا هجرة بيانات ولا Backfill.
"""

from decimal import Decimal

from django.db import transaction

from accounting.models import JournalEntry
from accounting.services import (
    customer_control_account,
    get_or_create_account,
    linked_account,
    post_journal,
    reverse_journal,
)
from core.clock import today as clock_today
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Cheque

# حساب وسيط لكل شركة، يُنشأ تلقائيًا عند أول استخدام (لا يحتاج إعدادًا يدويًا).
INTERIM_ACCOUNT_CODE = "2105"
INTERIM_ACCOUNT_NAME = "شيكات صادرة مستحقة"

# حساب ذمة شركات التأمين في الشجرة المبذورة — الطرف المدين في ذمة التأمين
# وفي قيد استلام شيك التأمين (بند ٣).
# أوراق القبض البديلة: تُستخدم حين يكون الحساب المربوط أوراقَ قبض هو نفسه
# 1120 (شركة ربطته قبل وجود الحساب المستقل) — وإلا صار قيد الاستلام مدينًا
# دائنًا على الحساب نفسه بلا أثر.
NOTES_RECEIVABLE_FALLBACK_CODE = "1125"
NOTES_RECEIVABLE_FALLBACK_NAME = "أوراق قبض — شيكات تحت التحصيل"


def enabled(company) -> bool:
    """مفتاح الشركة؛ الشيكات المسجلة قبل تفعيله لا تتأثر."""
    return bool(getattr(company, "post_dated_cheques_enabled", False))


def is_post_dated_issued(cheque) -> bool:
    """شيك صادر يستحق اليوم أو بعده — يُرحَّل عند الإصدار (fix3-5).

    مستحق اليوم كان بلا قيد إصدار: ذمة المورد تبقى قائمة والوسيط فارغًا
    حتى الصرف، فتقرير اليوم يخالف الورقة المسلمة فعلًا. شموله يجعل
    الإصدار والتحصيل في اليوم نفسه قيدين متعاقبين يقفلان الوسيط.
    """
    if cheque.kind != Cheque.Kind.ISSUED:
        return False
    return bool(cheque.due_date and cheque.due_date >= clock_today())


def is_post_dated_received(cheque) -> bool:
    """شيك وارد يستحق اليوم أو بعده (بند ٣٢ + fix3-5: مستحق اليوم له قيد استلام)."""
    if cheque.kind != Cheque.Kind.RECEIVED:
        return False
    return bool(cheque.due_date and cheque.due_date >= clock_today())


def interim_account(company):
    return get_or_create_account(company, INTERIM_ACCOUNT_CODE)


def _allocation_split(cheque):
    """خطة الشيك مقسومة: سطور الفواتير وسطور استحقاقات المصروف.

    السطر القديم (بلا نوع مستند) فاتورة، فتبقى الخطط القائمة كما هي.
    """
    invoice_rows, accrual_rows = [], []
    for row in cheque.allocations.all().order_by("id"):
        if not row.amount:
            continue
        if row.accrual_id:
            accrual_rows.append({"accrual": row.accrual, "amount": row.amount})
        elif row.invoice_id:
            invoice_rows.append({"invoice": row.invoice_id, "amount": row.amount, "amount_fc": row.amount_fc})
    return invoice_rows, accrual_rows


def _plan_allocations(cheque):
    """خطة الشيك كتخصيصات للدفعة — فقط لو غطّت المبلغ كاملًا.

    خطة ناقصة لا تُمرَّر: create_supplier_payment يرفض تخصيصًا لا يساوي
    المبلغ، والسداد يبقى على مستوى المورّد (FIFO للعرض) كما كان.
    """
    # بند ٥ (عالٍ): المبلغ الأجنبي الموزَّع يمرّ كما هو. إسقاطه كان يجعل
    # دفعة الإصدار تعيد تحويل المبلغ المحلي بسعر يوم السداد (62,000 ÷ 30 =
    # 2,066.67)، فيُرفض الشيك الصادر الأجنبي المؤجل كله برسالة «المبلغ
    # الأجنبي المسدد يتجاوز المتبقي (2,000)».
    rows = [
        {"invoice": row.invoice_id, "amount": row.amount, "amount_fc": row.amount_fc}
        for row in cheque.allocations.all()
        if row.invoice_id and row.amount
    ]
    if not rows:
        return None
    if sum((row["amount"] for row in rows), Decimal("0")) != cheque.amount:
        return None
    return rows


@transaction.atomic
def post_issue(cheque, *, user=None, branch=None, force=False, entry_date=None):
    """يُرحّل أثر الشيك المؤجل عند الإصدار. يعيد الدفعة أو None.

    لا يفعل شيئًا لو المفتاح مقفول أو الشيك غير مؤجل أو سبق ترحيله.
    force: إعادة ترحيل إصدار شيك مؤجل أُلغي ثم عُكس إلغاؤه بعد مرور
    استحقاقه (جديد5) — الورقة مؤجلة الأصل ولو صارت مستحقة اليوم.
    entry_date: تاريخ ترحيل زوج الإصدار بدل تاريخ إصدار الشيك — يستخدمه
    عكس الارتداد ليرحّل الإعادة بتاريخ الإجراء، فلا يقع قيد في فترة
    مقفلة ولا يعود بتاريخ إصدار قديم.
    """
    if cheque.post_dated_issue_payment_id or cheque.post_dated_interim_entry_id:
        return None
    if not enabled(cheque.company):
        return None
    if not force and not is_post_dated_issued(cheque):
        return None
    if force and cheque.kind != Cheque.Kind.ISSUED:
        return None
    if cheque.treasury_account_id is None:
        raise ValueError("الشيك الصادر المؤجل يحتاج حساب بنك حتى يُسجَّل قيده عند الإصدار — اختر البنك المسحوب عليه.")
    from purchasing.services import create_supplier_payment

    if branch is None:
        # فرع الشيك أولًا، ثم فرع البنك، ثم فرع المستخدم، ثم الرئيسي —
        # نفس قاعدة التحصيل حتى يقع قيد الإصدار على فرع الشيك لا غيره.
        from .services import _cheque_branch

        branch = _cheque_branch(cheque, user=user, account=cheque.treasury_account)
    account = interim_account(cheque.company)
    # القيد الوسيط أولًا: البنك يُدان بالمبلغ ثم تُخصم منه الدفعة، فلا
    # يمرّ الرصيد بمنطقة سالبة في منتصف العملية ولو كان الرصيد صفرًا.
    # التخصيص: خطة الشيك إن غطّت المبلغ كاملًا، وإلا التخصيص الافتراضى
    # المبنى على الفاتورة المربوطة (كما فى التحصيل). بلا هذا كان السند
    # يوزّع المبلغ FIFO على أقدم فواتير المورّد، فتُسدَّد فاتورة أخرى وتبقى
    # فاتورة الشيك «غير مسددة» فى نظر المستخدم.
    invoice_rows, accrual_rows = _allocation_split(cheque)
    planned_total = sum((row["amount"] for row in invoice_rows), Decimal("0")) + sum(
        (row["amount"] for row in accrual_rows), Decimal("0")
    )
    if planned_total != cheque.amount:
        # خطة ناقصة أو غائبة: كل المبلغ على الفواتير كما كان (توافق للخلف).
        invoice_rows, accrual_rows = _plan_allocations(cheque), []
        if invoice_rows is None:
            from .services import _default_allocations_for_linked_invoice

            invoice_rows = _default_allocations_for_linked_invoice(cheque, cheque.amount, branch)
    # حارس صريح: أى مسار تخصيص يرجّع None يعني «بلا تخصيص» لا خطأ.
    allocations = invoice_rows or []
    interim = post_treasury_transaction(
        company=cheque.company,
        treasury_account=cheque.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=cheque.amount,
        transaction_date=entry_date or cheque.issue_date,
        description=f"قيد وسيط: شيك صادر مؤجل رقم {cheque.cheque_number} — {cheque.bank_name}",
        counterpart_account=account,
        created_by=user,
        branch=branch,
        journal_source_type="cheque_post_dated",
        journal_source_id=cheque.pk,
    )
    payment = None
    # الجزء غير الموزَّع على استحقاقات مصروف يقع على المورّد: بتخصيص إن وُجد،
    # وبلا تخصيص (سلوك ما قبل الخطة: على مستوى المورّد) إن لم تُغطَّ الفواتير
    # المبلغ أو لا فاتورة مربوطة. بلا هذا كان شيك بلا خطة يترك ذمة المورّد
    # بلا خصم، فيبقى 1155 دائنًا وحده.
    accrual_total = sum((row["amount"] for row in accrual_rows), Decimal("0"))
    payment_amount = cheque.amount - accrual_total
    if payment_amount > 0:
        payment = create_supplier_payment(
            company=cheque.company,
            branch=branch,
            supplier=cheque.supplier,
            treasury_account=cheque.treasury_account,
            payment_date=entry_date or cheque.issue_date,
            amount=payment_amount,
            notes=f"شيك صادر مؤجل رقم {cheque.cheque_number} — {cheque.bank_name}",
            user=user,
            allocations=allocations or None,
            # وسم قيد الدفعة بمصدر الشيك المؤجل: التسوية البنكية تستبعد زوج
            # الإصدار بمصدر قيده لا برابط حي يمسحه الارتداد/الإلغاء (جديد4).
            journal_source_type="cheque_post_dated",
            journal_source_id=cheque.pk,
        )
    # الجزء الموزَّع على استحقاقات مصروف: دفعة استحقاق على البنك المسحوب
    # عليه (مدين 2120 / دائن البنك). مع زوج الحركة الوسيط أعلاه يصير الصافي
    # مدين 2120 / دائن 1155 — نفس شكل قيد الفاتورة بلا أي منطق جديد.
    for row in accrual_rows:
        from accruals.services import pay_accrual

        accrual_payment = pay_accrual(
            row["accrual"],
            treasury_account=cheque.treasury_account,
            amount=row["amount"],
            payment_date=entry_date or cheque.issue_date,
            created_by=user,
            branch=branch,
        )
        accrual_payment.cheque = cheque
        accrual_payment.save(update_fields=["cheque"])
    cheque.post_dated_issue_payment_id = payment.pk if payment is not None else None
    cheque.post_dated_interim_entry = interim.journal_entry
    # جديد٤: سجل دائم بقيود زوج الإصدار — undo_issue يمسح الرابطين
    # الحيّين، فكانت التسوية البنكية تستبعدهما بالرابط وحده ويعودان
    # بندين معلّقين ±المبلغ بعد الارتداد/الإلغاء. السجل لا يُمسح أبدًا.
    history = list(cheque.post_dated_issue_entry_ids or [])
    for entry_id in (
        interim.journal_entry_id,
        payment.treasury_transaction.journal_entry_id
        if payment is not None and payment.treasury_transaction_id
        else None,
    ):
        if entry_id and entry_id not in history:
            history.append(entry_id)
    cheque.post_dated_issue_entry_ids = history
    cheque.save(update_fields=["post_dated_issue_payment_id", "post_dated_interim_entry", "post_dated_issue_entry_ids"])
    return payment


@transaction.atomic
def post_clearance(
    cheque, *, user=None, treasury_account, clear_date, confirm_negative_treasury=None, branch=None, amount=None
):
    """تصفية الشيك المؤجل عند التحصيل: مدين 2105 / دائن البنك.

    يعيد حركة الخزينة (وقيدها) أو None لو الشيك ليس على المسار المؤجل.
    amount: الجزء المصروف الآن (بند ٤٩: التحصيل الجزئي يقفل الجزء وحده).
    """
    # شيك صادر كل توزيعه على استحقاقات مصروف: بلا دفعة مورّد، لكن قيد
    # الإصدار (والوسيط 1155) قائم — فلا يُفوَّت قيد الصرف.
    if cheque.post_dated_issue_payment_id is None and cheque.post_dated_interim_entry_id is None:
        return None
    account = interim_account(cheque.company)
    cleared_amount = Decimal(amount) if amount is not None else cheque.amount
    return post_treasury_transaction(
        company=cheque.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=cleared_amount,
        transaction_date=clear_date,
        description=f"تحصيل شيك صادر مؤجل رقم {cheque.cheque_number} — {cheque.bank_name}",
        counterpart_account=account,
        created_by=user,
        branch=branch if branch is not None else cheque.branch,
        confirm_negative_treasury=confirm_negative_treasury,
        journal_source_type="cheque_post_dated_clearance",
        journal_source_id=cheque.pk,
    )


def settlement_account(cheque):
    """حساب ذمة الطرف الذي يسدده الشيك — دائن قيد الاستلام/التحصيل.

    عميل أو مريض: 1100 (ذمم العملاء/المرضى). شركة تأمين: 1120 (ذمم شركات
    التأمين). قبل بند ٣ كان 1100 محفورًا، فشيك التأمين يدين 1100 بدل ذمة
    التأمين: 1120 يبقى مدينًا بالمطالبة و1100 يصير دائنًا شبحيًا، وتُقبل
    مطالبة/تحصيل ثانٍ لأن الذمة لم تُسدد.
    """
    if cheque.party_type == Cheque.PartyType.INSURANCE:
        from accounting.services import insurance_receivable_account

        return insurance_receivable_account(cheque.company)
    return customer_control_account(cheque.company)


def notes_receivable_account(company, cheque=None):
    """حساب أوراق القبض المدين — من ربط الحسابات، مع بديل آمن.

    شركة ربطت 1120 أوراقَ قبض وشيكها شيك تأمين: المدين والدائن على الحساب
    نفسه فيصير القيد صفرًا. البديل 1125 يحفظ الأثر حتى يصحّح الربط.
    """
    notes = linked_account(company, "notes_receivable_account")
    if cheque is not None and settlement_account(cheque).pk == notes.pk:
        return get_or_create_account(company, NOTES_RECEIVABLE_FALLBACK_CODE)
    return notes


def _receipt_counterpart_lines(cheque, entry_date):
    """سطور الطرف الدائنة في قيد استلام الشيك الوارد — بفرق العملة المحقق.

    بند ٤ (عالٍ): الشيك الوارد الأجنبي المؤجل كان يُقيَّد دائنًا 1100 بمبلغ
    الشيك كاملًا، بينما الفاتورة مدينة بالقيمة الدفترية (1,000$ × 30 =
    30,000 مقابل شيك 31,000). فيصير 1100 دائنًا شبحيًا −1,000 و4710 صفرًا
    رغم أن الفرق محقق — بعكس المسار الفوري الذي يعترف به في الإيصال.
    هنا يُقيَّد 1100 بالقيمة الدفترية للفواتير الموزَّعة، والفرق في
    4710/5710 كما في `create_customer_receipt`.

    شيك بلا خطة (رصيد الطرف، أو شيك مريض/تأمين) يبقى كما كان: دائن حساب
    الطرف بمبلغ الشيك كاملًا.

    يعيد (السطور، صافي الفرق غير المحقق المنقول للمحقق).
    """
    allocations = list(cheque.allocations.all().order_by("id"))
    if not allocations:
        return (
            [{"account": settlement_account(cheque), "debit": Decimal("0"), "credit": cheque.amount}],
            Decimal("0"),
        )
    from currency.services import settled_invoice_fx
    from retail.models import SalesInvoice
    from retail.services import invoice_remaining_for_allocation

    carrying_total = Decimal("0")
    gains = Decimal("0")
    losses = Decimal("0")
    unrealized = Decimal("0")
    allocated_total = Decimal("0")
    for row in allocations:
        invoice = SalesInvoice.objects.filter(pk=row.invoice_id, company=cheque.company).first()
        allocated_total += row.amount
        if invoice is None:
            carrying_total += row.amount
            continue
        fx = settled_invoice_fx(
            cheque.company,
            kind="SALES",
            invoice=invoice,
            cash_amount=row.amount,
            settlement_date=entry_date,
            remaining_base_original=invoice_remaining_for_allocation(cheque.company, invoice),
            amount_fc=row.amount_fc,
        )
        if fx is None:
            carrying_total += row.amount
            continue
        carrying_total += fx["carrying_settled"]
        if fx["realized_signed"] > 0:
            gains += fx["realized_signed"]
        elif fx["realized_signed"] < 0:
            losses += -fx["realized_signed"]
        unrealized += fx["carrying_settled"] - fx["settled_original_base"]
    # الجزء غير الموزَّع من الشيك يبقى على ذمة الطرف كما كان.
    unallocated = cheque.amount - allocated_total
    lines = [
        {
            "account": customer_control_account(cheque.company),
            "debit": Decimal("0"),
            "credit": carrying_total + unallocated,
        }
    ]
    if gains > 0:
        lines.append(
            {
                "account": linked_account(cheque.company, "realized_fx_gain_account"),
                "debit": Decimal("0"),
                "credit": gains,
            }
        )
    if losses > 0:
        lines.append(
            {
                "account": linked_account(cheque.company, "realized_fx_loss_account"),
                "debit": losses,
                "credit": Decimal("0"),
            }
        )
    return lines, unrealized


def _is_advance_cheque(cheque) -> bool:
    """شيك وارد مؤجل لرصيد العميل: دفعة مقدمة لا سداد فواتير.

    بلا خطة توزيع وموجَّه لرصيد الطرف (allocate_to_balance) — نفس الحالة
    التي كانت تُقيَّد دائنًا 1100، فيظهر العميل مدينًا وقد دفع، وتُسجَّل
    الدفعة المقدمة مرة ثانية عند أي إيصال نقدي لاحق (تحصيل مزدوج).
    """
    if cheque.kind != "RECEIVED" or cheque.customer_id is None:
        return False
    if cheque.allocation_mode != "BALANCE":
        return False
    if cheque.allocations.exists():
        return False
    # شيك على رصيد عميل مدين يسدّد ذمته (يبقى دائن 1100 كما هو). الشيك
    # دفعة مقدمة فقط حين لا يكون على العميل رصيد مفتوح يسدّده.
    from retail.services import customer_outstanding

    return customer_outstanding(cheque.company, cheque.customer) <= 0


def _advance_ledger_account(company):
    from accounting.services import customer_advance_account

    return customer_advance_account(company)


def _record_advance_from_cheque(cheque, entry, *, user=None):
    """يسجّل الدفعة المقدمة على 2140 لقيد استلام شيك مؤجل — مرة واحدة."""
    from core.services import next_number
    from retail.models import CustomerAdvance

    key = f"cheque-{cheque.pk}"
    existing = CustomerAdvance.objects.filter(company=cheque.company, idempotency_key=key).first()
    if existing is not None:
        return existing
    # الفرع إلزامي في الدفعة المقدمة: شيك بلا فرع (مستند قديم أو مسار خدمة)
    # يأخذ فرع قيد الاستلام، وإلا الفرع الرئيسي.
    branch = cheque.branch or getattr(entry, "branch", None)
    if branch is None:
        branch = cheque.company.branches.filter(is_main=True).first()
    return CustomerAdvance.objects.create(
        company=cheque.company,
        branch=branch,
        customer=cheque.customer,
        # لا خزينة: الشيك ورقة لم تُحصَّل بعد (مدين أوراق قبض 1125).
        treasury_account=None,
        ledger_account=_advance_ledger_account(cheque.company),
        number=next_number(cheque.company, "customer_advance_counter", "ADV"),
        advance_date=entry.entry_date,
        amount=cheque.amount,
        tax_rate=Decimal("0"),
        tax_amount=Decimal("0"),
        notes=(f"شيك وارد مؤجل رقم {cheque.cheque_number} — {cheque.bank_name} (قيد الاستلام {entry.number})"),
        created_by=user,
        idempotency_key=key,
    )


@transaction.atomic
def post_receipt(cheque, *, user=None, branch=None, force=False, entry_date=None):
    """بند ٣٢: الشيك الوارد المؤجل — قيد واحد مباشر عند الاستلام.

    مدين أوراق قبض / دائن العميل (1100) — **بلا أي سطر على البنك**:
    الشيك ورقة في الدرج لم تلمس البنك بعد، فأي حركة بنكية هنا تُدخل
    قبضًا وصرفًا لم يحدثا في كشف البنك وتعطّل المطابقة. الحساب من ربط
    الحسابات (`notes_receivable_account`) لا من كود محفور.
    """
    if cheque.post_dated_receipt_entry_id:
        return None
    if not enabled(cheque.company):
        return None
    # force: إعادة ترحيل قيد الاستلام لشيك مؤجل سبق استلامه ثم ارتد بعد
    # التحصيل — تاريخ استحقاقه قد يكون مضى، وهو ما زال ورقة مؤجلة.
    if not force and not is_post_dated_received(cheque):
        return None
    notes = notes_receivable_account(cheque.company, cheque)
    entry_date = entry_date or cheque.issue_date
    # شيك مقدمة (بلا خطة توزيع، لرصيد العميل): الالتزام إيراد مقدم 2140 لا
    # دائن 1100 — وإلا ظهر العميل مدينًا وقد دفع، وبقيت الدفعة غير مسجَّلة
    # فتُحصَّل مرة ثانية بإيصال نقدي.
    advance_cheque = _is_advance_cheque(cheque)
    if advance_cheque:
        counterpart_lines = [
            {"account": _advance_ledger_account(cheque.company), "debit": Decimal("0"), "credit": cheque.amount}
        ]
        unrealized = Decimal("0")
    else:
        counterpart_lines, unrealized = _receipt_counterpart_lines(cheque, entry_date)
    entry = post_journal(
        company=cheque.company,
        # خامسًا-٢ / fix3-new2: إعادة استلام بعد ارتداد تُؤرخ بتاريخ
        # إعادة التحصيل لا بتاريخ الإصدار الأصلي — الأصلي قد يقع في
        # سنة مقفلة فيُرفض أو يُرحَّل رجعيًا فيها. الاستلام الأول
        # بتاريخ الإصدار كما كان.
        entry_date=entry_date,
        description=f"استلام شيك وارد مؤجل رقم {cheque.cheque_number} — {cheque.bank_name}",
        lines=[{"account": notes, "debit": cheque.amount, "credit": Decimal("0")}] + counterpart_lines,
        created_by=user,
        branch=branch,
        source_type="cheque_post_dated",
        source_id=cheque.pk,
    )
    if unrealized != 0:
        from currency.services import reclassify_settled_unrealized_fx

        reclassify_settled_unrealized_fx(
            company=cheque.company,
            unrealized=unrealized,
            entry_date=entry_date,
            settlement_entry=entry,
            user=user,
            branch=branch,
            label="استلام شيك وارد مؤجل",
        )
    if advance_cheque:
        _record_advance_from_cheque(cheque, entry, user=user)
    cheque.post_dated_receipt_entry = entry
    cheque.save(update_fields=["post_dated_receipt_entry"])
    return entry


@transaction.atomic
def ensure_receipt_entry(cheque, *, user=None, branch=None, entry_date=None):
    """يضمن أن الشيك المؤجل له قيد استلام قائم — يعيده لو انعكس.

    ارتداد شيك مؤجل بعد تحصيله يمحو أثر استلامه (undo_issue)، فإعادة
    تحصيله كانت تُحوّله إلى إيصال عميل عادي: الأرقام تتفق لكن الشيك يفقد
    رابطه بقيد استلامه ويخرج من تقارير الشيك المؤجل. هنا يُرحّل الاستلام
    من جديد قبل التحصيل، فيبقى الشيك مؤجلًا في السجل والحركة معًا.
    """
    if cheque.kind != Cheque.Kind.RECEIVED or not enabled(cheque.company):
        return None
    # بلا رابط استلام سابق لا شيء يُعاد: الشيك العادي (غير المؤجل) مساره
    # إيصال عميل عند التحصيل، ولا يُرحَّل له قيد استلام إطلاقًا.
    if not cheque.post_dated_receipt_entry_id:
        return None
    from accounting.models import JournalEntry

    entry = JournalEntry.objects.filter(pk=cheque.post_dated_receipt_entry_id).first()
    if entry is not None and entry.status != JournalEntry.Status.REVERSED:
        return entry
    # القيد معكوس: يُفكّ الربط ليُرحَّل استلام جديد صحيح.
    cheque.post_dated_receipt_entry = None
    cheque.save(update_fields=["post_dated_receipt_entry"])
    return post_receipt(cheque, user=user, branch=branch, force=True, entry_date=entry_date)


def post_receipt_clearance(
    cheque,
    *,
    user=None,
    treasury_account,
    clear_date,
    confirm_negative_treasury=None,
    branch=None,
    amount=None,
):
    """تحصيل الشيك الوارد المؤجل: مدين البنك / دائن أوراق قبض.

    amount: الجزء المحصَّل الآن (بند ٤٩) — الباقي يبقى في أوراق القبض.
    """
    if cheque.post_dated_receipt_entry_id is None:
        return None
    notes = notes_receivable_account(cheque.company, cheque)
    cleared_amount = Decimal(amount) if amount is not None else cheque.amount
    return post_treasury_transaction(
        company=cheque.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=cleared_amount,
        transaction_date=clear_date,
        description=f"تحصيل شيك وارد مؤجل رقم {cheque.cheque_number} — {cheque.bank_name}",
        counterpart_account=notes,
        created_by=user,
        branch=branch if branch is not None else cheque.branch,
        confirm_negative_treasury=confirm_negative_treasury,
        journal_source_type="cheque_post_dated_clearance",
        journal_source_id=cheque.pk,
    )


@transaction.atomic
def undo_issue(cheque, *, user=None, entry_date=None):
    """يلغي أثر الإصدار (إلغاء الشيك أو ارتداده): يردّ الذمم ويُقفل الوسيط.

    عكس الدفعة يعيد رصيد المورد وتخصيصات فواتيره، وعكس القيد الوسيط يردّ
    البنك. الأثران معًا يمحوان قيد الإصدار، فيبقى الشيك بلا أثر محاسبي
    كأنه لم يُحرَّر — وهو الصحيح لشيك أُلغي أو ارتد قبل التحصيل.
    """
    has_accrual_payments = cheque.accrual_payments.filter(status="POSTED").exists()
    if (
        not cheque.post_dated_issue_payment_id
        and not cheque.post_dated_interim_entry_id
        and not cheque.post_dated_receipt_entry_id
        and not has_accrual_payments
    ):
        # بند ٣٢: الشيك الوارد المؤجل له قيد استلام وحده (بلا دفعة إصدار ولا
        # وسيط) — الحراسة القديمة كانت تُخرج منه فلا يُعكس قيده أبدًا.
        return None
    reversal = None
    if cheque.post_dated_issue_payment_id:
        from purchasing.models import SupplierPayment
        from purchasing.services import reverse_supplier_payment

        payment = SupplierPayment.objects.filter(pk=cheque.post_dated_issue_payment_id, company=cheque.company).first()
        if payment is None:
            raise ValueError("دفعة إصدار الشيك المؤجل غير موجودة — راجع سجل التدقيق.")
        if payment.status != "REVERSED":
            reversal = reverse_supplier_payment(
                payment, user=user, entry_date=entry_date, allow_cheque_clearance=True
            ).reversal_entry
    # دفعات الاستحقاق المربوطة بالشيك: تُعكس بدالتها الموجودة (تُعيد المبلغ
    # للالتزام وتردّ البنك)، فلا تبقى 2120 مدينة بعد إلغاء الشيك.
    for accrual_payment in cheque.accrual_payments.filter(status="POSTED"):
        from accruals.services import reverse_accrual_payment

        reverse_accrual_payment(accrual_payment.pk, actor=user)
    if cheque.post_dated_interim_entry_id:
        entry = JournalEntry.objects.filter(pk=cheque.post_dated_interim_entry_id, company=cheque.company).first()
        if entry is not None and entry.status != JournalEntry.Status.REVERSED:
            reverse_journal(entry, created_by=user, entry_date=entry_date)
    if cheque.post_dated_receipt_entry_id:
        receipt_entry = JournalEntry.objects.filter(
            pk=cheque.post_dated_receipt_entry_id, company=cheque.company
        ).first()
        if receipt_entry is None:
            raise ValueError("قيد استلام الشيك المؤجل غير موجود — راجع سجل التدقيق.")
        if receipt_entry.status != JournalEntry.Status.REVERSED:
            reverse_journal(receipt_entry, created_by=user, entry_date=entry_date)
    cheque.post_dated_issue_payment_id = None
    # قيد الاستلام يبقى مربوطًا (معكوسًا) حتى تعرف إعادة التحصيل أنه شيك
    # مؤجل سبق استلامه — محوه كان يُحوّل الشيك إلى إيصال عميل عادي.
    cheque.post_dated_interim_entry = None
    cheque.save(update_fields=["post_dated_issue_payment_id", "post_dated_interim_entry"])
    return reversal
