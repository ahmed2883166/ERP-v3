"""خدمات المقاولات — كل ترحيل يمر عبر post_journal أو حركة خزينة.

قواعد ثابتة: لا حذف صامت؛ العكس بقيد عكسي أو بحركة خزينة عكسية فقط؛
كل صرف يُرفض عند عدم كفاية الرصيد؛ كل مستند يتحقق من الفترة المفتوحة
عبر post_journal نفسه.
"""

import datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

from django.db import transaction
from django.db.models import F, Q, Sum

from accounting.models import ChartOfAccount, JournalLine
from accounting.services import (
    _check_period_open,
    account_in_tree,
    customer_advance_account,
    contract_revenue_account,
    customer_control_account,
    input_vat_account,
    linked_account,
    post_journal,
    project_cost_account,
    retention_payable_account,
    retention_receivable_account,
    reverse_journal,
    stock_count_variance_account_for_seeding,
    supplier_control_account,
    wht_receivable_account,
)
from audit.decorators import audited
from audit.services import log_action
from core.clock import today as clock_today
from core.services import assert_not_self_approval, next_number
from core.posting_dates import assert_not_future
from core.numbering import assert_posting_date_order, document_label
from core.numbering import assign_number as _assign_number_shared
from tax.services import assert_period_not_filed
from retail.accounts import ProductAccountResolver
from retail.tracking import consume_batch_fifo, consume_tracked_stock
from retail.models import Product, Stock, StockCostLayer
from retail.costing import (
    assert_stock_not_restored,
    consume_stock_detail,
    consume_stock_layers,
    restore_stock,
    restore_stock_layers,
)
from accounting.services import effective_linked_journal_q
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from .audit_trail import (
    BILLING_AUDIT_FIELDS,
    CERTIFICATE_AUDIT_FIELDS,
    COLLECTION_AUDIT_FIELDS,
    CONTRACT_ADVANCE_AUDIT_FIELDS,
    CONTRACT_ADVANCE_REFUND_AUDIT_FIELDS,
    DIRECT_EXPENSE_AUDIT_FIELDS,
    MATERIAL_ISSUE_AUDIT_FIELDS,
    PENALTY_SETTLEMENT_AUDIT_FIELDS,
    RETENTION_RELEASE_AUDIT_FIELDS,
    SUBCONTRACTOR_PAYMENT_AUDIT_FIELDS,
    adjustments_applied,
    advance_refund_label,
    billing_approved,
    billing_was_collected,
    billing_collection_reversed,
    billing_reversed,
    certificate_approved,
    certificate_created,
    contract_advance_created,
    contract_advance_refunded,
    contract_advance_refund_reversed,
    contract_advance_reversed,
    direct_expense_created,
    direct_expense_reversed,
    material_issue_posted,
    material_issue_reversed,
    penalty_settlement_created,
    penalty_settlement_reversed,
    retention_release_doc_label,
    retention_release_label,
    retention_release_created,
    retention_release_reversed,
    subcontractor_payment_created,
    subcontractor_payment_reversed,
)
from core.dates_ar import fmt_date_ar
from .models import (
    BillingCollection,
    BillingLine,
    Contract,
    ContractAdvance,
    ContractAdvanceRecovery,
    ContractAdvanceRefund,
    ContractPenaltySettlement,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
    DirectExpense,
    MaterialIssue,
    MaterialIssueReturn,
    MaterialLoss,
    ProjectResourceCost,
    ProgressBilling,
    RetentionRelease,
    SubcontractorCertificate,
    SubcontractorCertificateLine,
    SubcontractorContract,
    SubcontractorPayment,
    SubcontractorRetentionRelease,
)
from cost_centers.services import assert_expense_cost_center

CENT = Decimal("0.01")
# الكمية المنفَّذة من بند المقايسة = أعمال معتمَدة فقط (معتمَد/مدفوع).
# «المقدَّم» ليس تنفيذًا: مستخلص يتجاوز الكمية يُرفض عند الاعتماد ويبقى
# SUBMITTED — لا توجد حالة REJECTED في ProgressBilling.Status — فعدّه
# كان يحجز كمية المقايسة إلى الأبد ويمنع اعتماد مستخلص سليم بعد رفض
# مستخلص متجاوز. حارس التجاوز بين مستخلصين قائم على قفل العقد في
# approve_billing، فلا يعتمد على عدّ «المقدَّم».
BILLING_FINAL_STATUSES = (
    ProgressBilling.Status.APPROVED,
    ProgressBilling.Status.PAID,
)


def _next_number(company, counter_field: str, prefix: str) -> str:
    """ترقيم عبر عدّاد Sequence المركزي (قفل صف النوع وحده)."""
    return next_number(company, counter_field, prefix)


def assert_project_budget_allows(company, project, amount, *, actor=None, label="حركة"):
    """حارس ميزانية المشروع (M-020) — تحذير افتراضيًا ومنع اختياري.

    ميزانية المشروع في المقاولات كانت عرضًا في التقرير فقط: مصروف مباشر
    أو صرفية أو شهادة باطن تتجاوزها تمرّ بلا كلمة. هنا:
    - بلا ميزانية (صفر) لا حارس.
    - الافتراضي تحذير: الحركة تمرّ ويُسجَّل التجاوز في التدقيق، لأن
      ميزانية غير محدَّثة لا يجوز أن توقف عمل الشركة.
    - وإن فعّلت الشركة `block_over_budget_expense` فمن لا يحمل
      `budgets:override` يُرفض، وحامله يمرّ ويتسجَّل تجاوزه.
    """
    budget = _money(project.budget or Decimal("0"))
    if budget <= 0:
        return None
    committed = _money(project_cost_report(project)["total_cost"])
    amount = _money(amount)
    projected = _money(committed + amount)
    if projected <= budget:
        return None
    # مقاولات ١٠: ضبط المشروع يتقدم على ضبط الشركة (منع/تحذير/وراثة).
    enforcement = getattr(project, "budget_enforcement", "INHERIT")
    if enforcement == "BLOCK":
        blocked = True
    elif enforcement == "WARN":
        blocked = False
    else:
        blocked = bool(getattr(company, "block_over_budget_expense", False))
    can_override = False
    if actor is not None and getattr(actor, "pk", None) is not None:
        from permissions.services import user_has_permission

        can_override = bool(user_has_permission(actor, company, "budgets", "override"))
    if blocked and not can_override:
        raise ValueError(
            f"ميزانية المشروع «{project.name}» ({budget}) لا تكفي: المنفَق {committed} والمطلوب {amount} — "
            "الشركة تمنع الصرف فوق الميزانية. راجع الميزانية، أو احصل على صلاحية تجاوز الميزانية."
        )
    log_action(
        user=actor,
        company=company,
        action="budget_override",
        resource_type="project",
        object_id=project.pk,
        label=f"تجاوز ميزانية المشروع {project.name} — {label}",
        details={
            "label": label,
            "budget": str(budget),
            "committed": str(committed),
            "amount": str(amount),
            "blocked_mode": blocked,
            "override_used": can_override,
        },
    )
    return projected


def filed_vat_return_for(company, day):
    """إقرار قيمة مضافة مقدَّم/مسوّى يغطي هذا اليوم، أو None.

    بعد تقديم الإقرار تصبح أرقام فترته نهائية؛ فمستند داخل الفترة لا
    يُعكس ولا يُعاد ترحيله بأثر رجعي — التصحيح في فترة لاحقة.
    """
    from tax.models import VatReturn
    from tax.services import VAT_FILED_STATUSES

    if day is None:
        return None
    return (
        VatReturn.objects.filter(
            company=company,
            status__in=VAT_FILED_STATUSES,
            period_start__lte=day,
            period_end__gte=day,
        )
        .order_by("period_start", "pk")
        .first()
    )


def _accounts(company):
    """حسابات المقاولات — تُنشأ عند الحاجة لشركات أُنشئت قبل إضافتها.

    حساب المخزون **ليس** هنا: صرف المواد ومرتجعها وإتلافها تُقيَّد على حساب
    مخزون الصنف نفسه (منتج ← فئة ← ١٢٠٠ الافتراضي) عبر
    `ProductAccountResolver`، فمادة في فئة بحساب مخزون مخصص لا تخرج من ١٢٠٠
    الجذر. وحساب الضريبة يأتي من ربط إعدادات المحاسبة قبل الكود ٢١٠٠.
    """
    return {
        "receivable": customer_control_account(company),
        "retention_receivable": retention_receivable_account(company),
        "payable": supplier_control_account(company),
        "retention_payable": retention_payable_account(company),
        "revenue": contract_revenue_account(company),
        "project_cost": project_cost_account(company),
        "tax": input_vat_account(company),
        # دفعات العملاء المقدمة: تُقبض على 2140 وتُسترد داخل قيد المستخلص.
        "advance": customer_advance_account(company),
        "wht_receivable": wht_receivable_account(company),
    }


def assert_project_open_for_posting(project, *, label="المستند") -> None:
    """بوابة حالة المشروع (مقاولات ٣): مشروع مكتمل/ملغى لا يقبل ترحيلًا جديدًا.

    بعد إغلاق المشروع يبقى التحصيل وصرف المحجوز فقط (مساراتهما لا تمرّ
    هنا) — مستخلص/شهادة/مصروف جديد على مشروع مقفل تشغيليًا كان يُعتمد
    ويُرحَّل ما دام العقد غير ملغى.
    """
    from .models import Project

    if project is not None and project.status in (Project.Status.COMPLETED, Project.Status.CANCELLED):
        raise ValueError(
            f"المشروع «{project.name}» {project.get_status_display()} — لا يُرحَّل {label} جديد عليه. "
            "المسموح بعد الإغلاق: تحصيل المستخلصات وصرف/إفراج المحجوز فقط."
        )


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _require_company(company, document, label: str) -> None:
    """مستند مرتبط تابع لشركة أخرى — يُرفض بدل أن يُقرأ أو يُرحّل.

    المعرّف وحده لا يكفي: مستند الشركة «أ» قد يشير إلى مشروع أو عقد أو
    حساب خزينة من «ب» (صف قديم أو مسار داخلي يكتب بلا مسلسل)، فيُمرَّر
    بالمعرّف ويُرحّل على دفاتر الشركتين معًا. كل مستند مرتبط يمر من هنا.
    """
    if document is not None and document.company_id != company.pk:
        raise ValueError(f"{label} لا يتبع هذه الشركة.")


def _require_branch_scope(branch, branch_scope, label: str) -> None:
    """مستند على فرع خارج نطاق المستخدم المحدود بفرع — يُرفض في الخدمة.

    branch_scope = فرع الكتابة للمستخدم (write_branch_from_request):
    None لصاحب «كل الفروع»، وفرع المستخدم لغيره. الواجهة تفحص الكائن
    قبل الخدمة، لكن الاعتماد/الترحيل/العكس/الإفراج مسارات خدمة قد
    تُنادى بمعرّف مباشر، فلا يكفي فحص العرض وحده.
    """
    if branch_scope is None or branch is None:
        return
    if branch.pk != branch_scope.pk:
        raise ValueError(f"{label} على فرع آخر خارج نطاقك.")


def _require_project_branch(branch, project, label: str) -> None:
    """فرع المستند يجب أن يكون فرع مشروعه — وإلا اختلف الكتابان.

    مستند على فرع أ لمشروع فرع ب يجعل التكلفة/الحركة في دفتر فرع
    والإيراد أو المخزون في دفتر آخر. المشروع بلا فرع (صف قديم على
    مستوى الشركة) لا يفرض فرعًا.
    """
    if branch is None or project is None or project.branch_id is None:
        return
    if branch.pk != project.branch_id:
        raise ValueError(f"{label} لا يطابق فرع المشروع — استخدم فرع المشروع نفسه.")


def _require_treasury_branch(treasury_account, branch, label: str) -> None:
    """حساب الخزينة يجب أن يكون من فرع الحركة — وإلا صُرف من فرع آخر.

    حساب خزينة بلا فرع (قديم على مستوى الشركة) يمر كما في بقية الشاشات.
    """
    if treasury_account is None or branch is None or treasury_account.branch_id is None:
        return
    if treasury_account.branch_id != branch.pk:
        raise ValueError(f"{label} لا يطابق فرع الحركة — اختر خزينة من نفس الفرع.")


def _assert_billing_documents(billing: ProgressBilling, company) -> None:
    """مشروع المستخلص وعقده من شركة المستخلص نفسها."""
    _require_company(company, billing.project, "مشروع المستخلص")
    _require_company(company, billing.contract, "عقد المستخلص")


def _assert_certificate_documents(certificate: SubcontractorCertificate, company) -> None:
    """عقد الشهادة ومشروع العقد من الشركة نفسها."""
    _require_company(company, certificate.contract, "عقد الشهادة")
    _require_company(company, certificate.contract.project, "مشروع عقد الشهادة")


def _assert_payment_documents(payment: SubcontractorPayment, company) -> None:
    """عقد الدفعة وحساب خزينتها من الشركة نفسها."""
    _require_company(company, payment.contract, "عقد الدفعة")
    _require_company(company, payment.treasury_account, "حساب خزينة الدفعة")


def _assert_collection_documents(collection: BillingCollection, company) -> None:
    """مستخلص التحصيل وحساب خزينته من الشركة نفسها."""
    _require_company(company, collection.billing, "مستخلص التحصيل")
    _require_company(company, collection.treasury_account, "حساب خزينة التحصيل")


def _assert_retention_release_documents(release: RetentionRelease, company) -> None:
    """مستخلص الإفراج من الشركة نفسها."""
    _require_company(company, release.billing, "مستخلص الإفراج")


def _batch_chunks_from_layers(layer_breakdown):
    """شرائح تشغيلات مستخرجة من تفصيل طبقات قديم (وثائق قبل حفظ التفصيل).

    الطبقة تحمل معرّف تشغيلتها، فمجموع كميات طبقات التشغيلة نفسها هو
    ما خرج منها. تُحفظ بالترتيب الذي ظهرت به الطبقات (ترتيب FIFO).
    """
    totals: dict = {}
    order: list = []
    for chunk in layer_breakdown or []:
        batch_id = chunk.get("batch_id")
        if batch_id is None:
            continue
        if batch_id not in totals:
            totals[batch_id] = Decimal("0")
            order.append(batch_id)
        totals[batch_id] += Decimal(str(chunk["quantity"]))
    return [{"batch_id": batch_id, "quantity": str(totals[batch_id])} for batch_id in order]


def _document_batch_breakdown(document):
    """تفصيل تشغيلات مستند صرف/مرتجع — المحفوظ، وإلا المستنتج من الطبقات."""
    stored = list(document.batch_breakdown or [])
    if stored:
        return stored
    return _batch_chunks_from_layers(document.layer_breakdown)


def _batch_slice(chunks, *, offset, quantity, product):
    """شريحة كمية من تفصيل تشغيلات المصدر بترتيب حفظه.

    المرتجعات تستهلك من أول التفصيل تباعًا (offset = المرتجع التراكمي)،
    فما يردّه المرتجع الثاني هو ما يلي شرائح الأول — لا توزيع عشوائي
    ولا اختراع تشغيلة.
    """
    remaining = Decimal(str(quantity))
    skip = Decimal(str(offset))
    out = []
    for chunk in chunks:
        chunk_quantity = Decimal(str(chunk["quantity"]))
        if skip >= chunk_quantity:
            skip -= chunk_quantity
            continue
        available = chunk_quantity - skip
        skip = Decimal("0")
        take = min(available, remaining)
        if take > 0:
            out.append({"batch_id": chunk["batch_id"], "quantity": str(take)})
            remaining -= take
        if remaining <= 0:
            break
    if remaining > 0:
        raise ValueError(
            f"تفصيل تشغيلات {product.name} لا يغطي الكمية المطلوبة (باقي بلا تشغيلة {remaining}) — لا تُخترع تشغيلة."
        )
    return out


def _apply_batch_delta(*, chunks, company, branch, product, sign, label):
    """زيادة (sign=1) أو خصم (sign=-1) أرصدة تشغيلات بشرائح محفوظة."""
    from retail.models import ProductBatch

    for chunk in chunks:
        batch = ProductBatch.objects.select_for_update().filter(pk=chunk["batch_id"]).first()
        if batch is None:
            raise ValueError(f"تشغيلة المستند غير موجودة ({chunk['batch_id']}) — {label} غير ممكن.")
        if batch.company_id != company.pk or batch.branch_id != branch.pk or batch.product_id != product.pk:
            raise ValueError(f"التشغيلة {batch.batch_number} لا تخص {product.name} في هذا الفرع — {label} غير ممكن.")
        delta = Decimal(str(chunk["quantity"])) * Decimal(sign)
        new_quantity = batch.quantity + delta
        if new_quantity < 0:
            raise ValueError(f"رصيد التشغيلة {batch.batch_number} لا يكفي ({batch.quantity}) لـ{label} ({-delta}).")
        batch.quantity = new_quantity
        batch.save(update_fields=["quantity"])


def _assert_material_issue_documents(issue: MaterialIssue, company) -> None:
    """مشروع الصرفية وفرعها وصنفها من الشركة نفسها."""
    _require_company(company, issue.project, "مشروع الصرفية")
    _require_company(company, issue.branch, "فرع الصرفية")
    _require_company(company, issue.product, "صنف الصرفية")


def _assert_direct_expense_documents(expense: DirectExpense, company) -> None:
    """مشروع المصروف وفرعه وحساب خزينته من الشركة نفسها."""
    _require_company(company, expense.project, "مشروع المصروف")
    _require_company(company, expense.branch, "فرع المصروف")
    _require_company(company, expense.treasury_account, "حساب خزينة المصروف")


# ---------------------------------------------------------------------------
# عقود مقاولي الباطن ومدفوعاتهم
# ---------------------------------------------------------------------------


def approved_certificates_total(contract: SubcontractorContract) -> Decimal:
    """إجمالي شهادات الأعمال المعتمَدة على عقد (أساس الاستحقاق)."""
    total = SubcontractorCertificate.objects.filter(
        contract=contract,
        status=SubcontractorCertificate.Status.APPROVED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return _money(total)


def _unlinked_payments_total(contract: SubcontractorContract) -> Decimal:
    """مدفوعات مرحّلة بلا شهادة — تكلفتها تُعترف بها عند الدفع."""
    paid = SubcontractorPayment.objects.filter(
        contract=contract,
        status=SubcontractorPayment.Status.POSTED,
        certificate__isnull=True,
    ).aggregate(cash=Sum("amount"), held=Sum("retention_held"))
    return _money((paid["cash"] or Decimal("0")) + (paid["held"] or Decimal("0")))


def certificate_paid_total(certificate: SubcontractorCertificate) -> Decimal:
    """المسدَّد من شهادة = نقدي دفعاتها + محجوزها المحتجَز عند الاعتماد
    (+ محجوز يدوي قديم على دفعات شهادات ما قبل الاحتجاز التلقائي)."""
    paid = SubcontractorPayment.objects.filter(
        certificate=certificate,
        status=SubcontractorPayment.Status.POSTED,
    ).aggregate(cash=Sum("amount"), held=Sum("retention_held"))
    return _money(
        (paid["cash"] or Decimal("0")) + (paid["held"] or Decimal("0")) + (certificate.retention_amount or Decimal("0"))
    )


def certificate_net_payable(certificate: SubcontractorCertificate) -> Decimal:
    """صافي ما تستحقه الشهادة = أعمال + ضريبة − خصم منبع (المحجوز يُسوّى وحده).

    المحجوز لا يُضاف هنا لأنه محتجَز عند الاعتماد ويظهر في
    `certificate_paid_total`، فالسقف = الصافي − المسدَّد (نقدي + محجوز) =
    أعمال + ضريبة − خصم منبع − محجوز − نقدي. القياس على `amount` وحدها
    كان يسقّف الدفعة بأقل من الذمة بمقدار الضريبة وخصم المنبع.
    """
    return _money(
        (certificate.amount or Decimal("0"))
        + (certificate.tax_amount or Decimal("0"))
        - (certificate.withholding_amount or Decimal("0"))
    )


def subcontractor_outstanding(company, contract: SubcontractorContract) -> Decimal:
    """**المتبقي التعاقدي** لعقد مقاول باطن = قيمة العقد − المعتمَد (شهادات
    معتمَدة + مدفوعات بلا شهادة). الدفعات المرتبطة بشهادة جزء من الشهادة
    نفسها فلا تُحسب مرتين.

    ملاحظة: هذا رقم تعاقدي (سقف ما يمكن اعتماده) وليس مستحقًا دفتريًا —
    للمستحق الدفتري استخدم `subcontractor_ledger_outstanding`. الرقمان
    يختلفان بقيمة المحجوز والخصم من المنبع (يُخصمان من ذمة المورد عند
    الاعتماد)، وبالضريبة المستحقة له.
    """
    certified = approved_certificates_total(contract) + _unlinked_payments_total(contract)
    return _money(contract.amount - certified)


def subcontractor_ledger_outstanding(company, contract: SubcontractorContract) -> Decimal:
    """المستحق الدفتري لعقد مقاول باطن = رصيد حساب الموردين على قيوده.

    يُجمع من قيود الشهادات وقيود دفعاته (المدين يسدّد الذمة)، ويُدخل مع كل
    قيد قيدُ عكسه إن وُجد فيتلاشى الزوج وحده — فلا يحتاج فحص حالة المستند.

    الفرق عن `subcontractor_outstanding` مقصود: عقد ١٠٠٬٠٠٠ بشهادة ٣٠٬٠٠٠
    ومحجوز ١٠٪ متبقيه التعاقدي ٧٠٬٠٠٠، ومستحقه الدفتري ٢٧٬٠٠٠ لأن الاعتماد
    يقيّد 2000 بالصافي بعد المحجوز والخصم من المنبع.
    """
    payable = _accounts(company)["payable"]
    certificate_entries = list(
        SubcontractorCertificate.objects.filter(contract=contract, journal_entry__isnull=False).values_list(
            "journal_entry_id", flat=True
        )
    )
    payment_entries = list(
        SubcontractorPayment.objects.filter(
            contract=contract, treasury_transaction__journal_entry__isnull=False
        ).values_list("treasury_transaction__journal_entry_id", flat=True)
    )
    entry_ids = certificate_entries + payment_entries
    if not entry_ids:
        return _money(Decimal("0"))
    totals = JournalLine.objects.filter(
        Q(entry_id__in=entry_ids) | Q(entry__reversal_of_id__in=entry_ids),
        account=payable,
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return _money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


@transaction.atomic
@audited(
    action="create",
    resource_type="subcontractor_certificate",
    document=SubcontractorCertificate,
    fields=CERTIFICATE_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
    details=certificate_created,
)
def create_subcontractor_certificate(
    *,
    company,
    contract,
    certificate_date,
    amount,
    notes="",
    user=None,
    branch_scope=None,
    lines=None,
    tax_rate=Decimal("0"),
    withholding_rate=Decimal("0"),
) -> SubcontractorCertificate:
    """إنشاء مسودة شهادة أعمال — الاعتماد هو ما يرحّل قيد الاستحقاق.

    branch_scope: فرع المستخدم المحدود بفرع (write_branch_from_request)؛
    شهادة على عقد مشروع فرع آخر تُرفض هنا ولو وصل المعرّف بلا عرض.
    """
    amount = _money(amount)
    if contract.company_id != company.pk:
        raise ValueError("العقد لا ينتمي إلى هذه الشركة.")
    _require_branch_scope(contract.project.branch, branch_scope, "شهادة الأعمال")
    if contract.status != SubcontractorContract.Status.ACTIVE:
        raise ValueError("لا يمكن إصدار شهادة على عقد مقاول باطن غير ساري.")
    if lines:
        # البنود هي مصدر القيمة: المبلغ المدخل يُطابق مجموعها وإلا رُفض
        # (شهادة بمبلغ لا يفسّره أي بند هي العيب الأصلي — M-025).
        lines = list(lines)
        for line in lines:
            if line.get("quantity") is None or line.get("quantity") <= 0:
                raise ValueError("كمية بند الشهادة يجب أن تكون أكبر من صفر.")
            contract_line = line.get("contract_line")
            if contract_line is not None and contract_line.contract_id != contract.pk:
                raise ValueError("بند الشهادة يخص عقد مقاول باطن آخر.")
        lines_total = _money(
            sum((line["quantity"] * (line.get("unit_price") or Decimal("0")) for line in lines), Decimal("0"))
        )
        if amount is not None and _money(amount) != lines_total:
            raise ValueError(f"مجموع بنود الشهادة ({lines_total}) لا يطابق قيمتها ({amount}).")
        amount = lines_total
    if amount <= 0:
        raise ValueError("قيمة الشهادة يجب أن تكون أكبر من صفر.")
    # شهادة بتاريخ مستقبل تُرحّل تكلفة مشروع لم تُنفَّذ بعد (M-021).
    certificate_date = assert_not_future(certificate_date, label="تاريخ شهادة مقاول الباطن", today=clock_today())
    for label, rate in (("ضريبة القيمة المضافة", tax_rate), ("الخصم من المنبع", withholding_rate)):
        if rate is None:
            rate = Decimal("0")
        if rate < 0 or rate > 100:
            raise ValueError(f"نسبة {label} يجب أن تكون بين 0 و 100.")
    certificate = SubcontractorCertificate.objects.create(
        company=company,
        contract=contract,
        certificate_date=certificate_date,
        amount=amount,
        notes=notes,
        tax_rate=tax_rate or Decimal("0"),
        withholding_rate=withholding_rate or Decimal("0"),
        created_by=user,
    )
    for line in lines or []:
        contract_line = line.get("contract_line")
        SubcontractorCertificateLine.objects.create(
            certificate=certificate,
            contract_line=contract_line,
            description=line.get("description") or (contract_line.description if contract_line is not None else ""),
            quantity=line["quantity"],
            unit_price=line.get("unit_price") or Decimal("0"),
        )
    return certificate


def assert_certificate_lines(certificate):
    """شهادة عقد له بنود لا تُعتمد بمبلغ إجمالي بلا بنود (M-025).

    - عقد بلا بنود: لا شيء تُربط به الشهادة، فالمبلغ الإجمالي مقبول.
    - عقد ببنود: الشهادة تحتاج بنودًا، ومجموعها = قيمة الشهادة، ولا
      تتجاوز الكمية المعتمدة من أي بند مجموع كميته في العقد.
    """
    contract = certificate.contract
    contract_lines = list(contract.lines.all())
    lines = list(certificate.lines.select_related("contract_line"))
    if not contract_lines:
        return
    if not lines:
        raise ValueError("عقد مقاول الباطن له بنود — الشهادة تُعتمد ببنود مربوطة بالعقد، لا بمبلغ إجمالي.")
    total = _money(sum((line.amount for line in lines), Decimal("0")))
    if total != _money(certificate.amount):
        raise ValueError(f"مجموع بنود الشهادة ({total}) لا يطابق قيمتها ({certificate.amount}).")
    for line in lines:
        if line.contract_line_id is None:
            continue
        approved_qty = SubcontractorCertificateLine.objects.filter(
            contract_line_id=line.contract_line_id,
            certificate__status=SubcontractorCertificate.Status.APPROVED,
        ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
        if approved_qty + line.quantity > line.contract_line.quantity:
            # الشهادات المعتمدة السابقة هي التي حجزت الباقي — تُسمّى بأرقامها
            # فلا يبحث المستخدم عن سبب الرفض بلا دليل.
            blockers = "، ".join(
                f"{row['certificate__number']} ({_money(row['qty'])})"
                for row in SubcontractorCertificateLine.objects.filter(
                    contract_line_id=line.contract_line_id,
                    certificate__status=SubcontractorCertificate.Status.APPROVED,
                )
                .exclude(certificate=certificate)
                .values("certificate__number")
                .annotate(qty=Sum("quantity"))
                .order_by("certificate__number")
            )
            raise ValueError(
                f"الكمية المعتمدة من بند «{line.contract_line.description}» "
                f"({approved_qty + line.quantity}) تتجاوز كمية العقد ({line.contract_line.quantity})."
                + (f" الكمية محجوزة في شهادات أخرى: {blockers}." if blockers else "")
            )


@transaction.atomic
@audited(
    action="approve",
    resource_type="subcontractor_certificate",
    document=SubcontractorCertificate,
    source="certificate_id",
    fields=CERTIFICATE_AUDIT_FIELDS,
    label_field="number",
    details=certificate_approved,
)
def approve_subcontractor_certificate(
    certificate_id, *, company, actor=None, branch_scope=None
) -> SubcontractorCertificate:
    """اعتماد شهادة أعمال: مدين 6300 / دائن 2000 بالصافي + دائن 2300 بالمحجوز.

    التكلفة تُعترف بها هنا (أساس الاستحقاق) لا عند الدفع؛ والدفعة
    المرتبطة بالشهادة بعد ذلك تسدّد الذمة فقط.

    التزامن: يُقفل صف العقد أولًا ثم صف الشهادة — فحص المستحق يقرأ
    إذن حالةً محدَّثة ولا يعتمد اعتمادان متزامنان على العقد نفسه.
    (قفل العقد صريح هنا؛ قفل الشهادة بـ select_related كان يقفل
    صفوف العقد/الشركة المضمومة ضمنيًا، لكن الاعتماد على ذلك هش.)
    """
    contract_id = SubcontractorCertificate.objects.values_list("contract_id", flat=True).get(
        pk=certificate_id, company=company
    )
    SubcontractorContract.objects.select_for_update().get(pk=contract_id)
    certificate = (
        SubcontractorCertificate.objects.select_for_update()
        .select_related("company", "contract", "contract__project")
        .get(pk=certificate_id, company=company)
    )
    _assert_certificate_documents(certificate, company)
    assert_project_open_for_posting(certificate.contract.project, label="شهادة مقاول باطن")
    _require_branch_scope(certificate.contract.project.branch, branch_scope, "شهادة الأعمال")
    assert_project_budget_allows(
        company, certificate.contract.project, certificate.amount, actor=actor, label="شهادة مقاول باطن"
    )
    assert_certificate_lines(certificate)
    if certificate.status != SubcontractorCertificate.Status.DRAFT:
        raise ValueError("الشهادة ليست مسودة.")
    assert_not_self_approval(certificate.company_id, certificate.created_by_id, actor)
    if certificate.amount > subcontractor_outstanding(certificate.company, certificate.contract):
        raise ValueError(
            f"قيمة الشهادة ({certificate.amount}) تتجاوز المستحق للعقد "
            f"({subcontractor_outstanding(certificate.company, certificate.contract)})."
        )
    rate = certificate.contract.retention_rate or Decimal("0")
    if rate < 0 or rate > 100:
        raise ValueError("نسبة محجوز الضمان في العقد يجب أن تكون بين 0 و 100.")
    retention = _money(certificate.amount * rate / Decimal("100"))
    # الترقيم عند الاعتماد لا عند الإنشاء: المسودة تبقى بلا رقم، ولا
    # يُستهلك رقم من المسلسل لمستند قد لا يُعتمد أبدًا.
    assert_posting_date_order(
        certificate.company,
        SubcontractorCertificate,
        "certificate_date",
        certificate.certificate_date,
        posted_q=Q(status=SubcontractorCertificate.Status.APPROVED),
        label="شهادة أعمال مقاول باطن",
        exclude_pk=certificate.pk,
    )
    _assign_number_shared(certificate, "subcontractor_certificate_counter", "SCT")
    # ضريبة القيمة المضافة على المدخلات والخصم من المنبع (بند ٧٠): بلا
    # ضريبة يُقيَّد مستحق المقاول ناقصًا بمقدار الضريبة، وبلا خصم منبع
    # يُقيَّد مستحقًا كاملًا فيُنقص إقرار الخصم من المنبع. النسبتان
    # اختياريتان: صفر = السلوك القديم حرفيًا (شهادات قائمة لا تتغير).
    tax_rate = certificate.tax_rate or Decimal("0")
    withholding_rate = certificate.withholding_rate or Decimal("0")
    if tax_rate < 0 or tax_rate > 100:
        raise ValueError("نسبة ضريبة القيمة المضافة يجب أن تكون بين 0 و 100.")
    if withholding_rate < 0 or withholding_rate > 100:
        raise ValueError("نسبة الخصم من المنبع يجب أن تكون بين 0 و 100.")
    vat = _money(certificate.amount * tax_rate / Decimal("100"))
    withholding = _money(certificate.amount * withholding_rate / Decimal("100"))
    if retention + withholding > certificate.amount:
        raise ValueError(
            f"المحجوز ({retention}) والخصم من المنبع ({withholding}) يتجاوزان قيمة الشهادة "
            f"({certificate.amount}) — لا يبقى مستحق للمقاول."
        )
    accounts = _accounts(certificate.company)
    lines = [
        {"account": accounts["project_cost"], "debit": certificate.amount, "credit": Decimal("0")},
        {
            "account": accounts["payable"],
            "debit": Decimal("0"),
            "credit": _money(certificate.amount - retention - withholding + vat),
        },
    ]
    if retention > 0:
        lines.append({"account": accounts["retention_payable"], "debit": Decimal("0"), "credit": retention})
    if vat > 0:
        # لا كود حساب محفور: الحساب من ربط الحسابات المحاسبية للشركة،
        # وغياب الربط يوقف الترحيل برسالة تسمّي الربط الناقص.
        lines.append(
            {"account": linked_account(certificate.company, "input_vat_account"), "debit": vat, "credit": Decimal("0")}
        )
    if withholding > 0:
        lines.append(
            {
                "account": linked_account(certificate.company, "withholding_tax_account"),
                "debit": Decimal("0"),
                "credit": withholding,
            }
        )
    entry = post_journal(
        company=certificate.company,
        entry_date=certificate.certificate_date,
        description=f"استحقاق أعمال مقاول باطن — شهادة {document_label(certificate)} عقد {document_label(certificate.contract)}",
        lines=lines,
        source_type="subcontractor_certificate",
        source_id=certificate.pk,
        created_by=actor,
        # الشهادة بلا فرع خاص بها — قيدها يتبع فرع مشروع العقد.
        branch=certificate.contract.project.branch,
    )
    certificate.journal_entry = entry
    certificate.retention_amount = retention
    certificate.tax_amount = vat
    certificate.withholding_amount = withholding
    certificate.status = SubcontractorCertificate.Status.APPROVED
    certificate.save(
        update_fields=(
            "number",
            "journal_entry",
            "retention_amount",
            "tax_amount",
            "withholding_amount",
            "status",
        )
    )
    return certificate


def lock_contract_then_certificate(certificate_id, *, company) -> SubcontractorCertificate:
    """قاعدة ترتيب الأقفال الوحيدة لمستندات مقاولي الباطن: العقد قبل الشهادة.

    المسارات التي تقفل الصفين معًا (اعتماد الشهادة، الدفع على الشهادة، عكس
    الشهادة) لازم تمشي على الترتيب نفسه؛ مسار يقفل الشهادة ثم العقد يتعارض
    مع مسار يقفل العقد ثم الشهادة على نفس الصفوف، فتنتظر كل معاملة الأخرى
    إلى أن تنتهي مدة القفل. أي مسار جديد يقفل الاثنين يمرّ من هنا.
    """
    contract_id = (
        SubcontractorCertificate.objects.filter(pk=certificate_id, company=company)
        .values_list("contract_id", flat=True)
        .first()
    )
    if contract_id is not None:
        SubcontractorContract.objects.select_for_update().filter(pk=contract_id).first()
    return (
        SubcontractorCertificate.objects.select_for_update()
        .select_related("contract__project", "company")
        .get(pk=certificate_id, company=company)
    )


@transaction.atomic
def reverse_subcontractor_certificate(
    certificate_id, *, company, actor=None, branch_scope=None
) -> SubcontractorCertificate:
    """عكس شهادة أعمال معتمَدة: قيد عكسي يلغي استحقاق 6300/2000/2300
    (وضريبة المدخلات والخصم من المنبع إن وُجدا)، والمستند يصبح REVERSED
    فلا يُحتسب في تكلفة العقد ولا في المحجوز ولا في الكميات المعتمدة.

    بلا هذا العكس كانت الشهادة المعتمَدة نهائية: خطأ في المبلغ أو في العقد
    يترك تكلفة مشروع وذمة ومحجوزًا إلى الأبد وبلا مستند يصحّحها.
    """
    # ترتيب الأقفال: العقد ثم الشهادة — كما في الاعتماد والدفع (انظر
    # lock_contract_then_certificate). كان هنا شهادة ثم عقد، وهو عكس ترتيب
    # مسار الدفع، فمعاملتان على الشهادة نفسها تنتظر كل منهما الأخرى.
    certificate = lock_contract_then_certificate(certificate_id, company=company)
    _require_branch_scope(certificate.contract.project.branch, branch_scope, "عكس شهادة أعمال")
    if certificate.status != SubcontractorCertificate.Status.APPROVED:
        raise ValueError("لا توجد شهادة معتمَدة لعكسها.")
    if certificate.journal_entry is None:
        raise ValueError("الشهادة بلا قيد استحقاق مرحّل — راجع المستند.")
    # صف العقد مقفول أصلًا في lock_contract_then_certificate: العكس يغيّر
    # المحجوز المتاح وصافي المستحق، فلا يتزامن مع اعتماد أو دفع على العقد.
    posted_payments = SubcontractorPayment.objects.filter(
        certificate=certificate, status=SubcontractorPayment.Status.POSTED
    ).exists()
    if posted_payments:
        raise ValueError(f"على الشهادة {document_label(certificate)} دفعات مرحّلة — اعكس الدفعات أولًا ثم اعكس الشهادة.")
    # المحجوز مجمَّع على العقد: عكس الشهادة يزيل محجوزها، فلا يجوز أن يصبح
    # المتاح سالبًا (محجوز صُرف بالفعل على حساب شهادة أخرى أو هذه).
    remaining = _money(subcontractor_retention_held(certificate.contract) - (certificate.retention_amount or 0))
    if remaining < 0:
        raise ValueError(
            f"عكس الشهادة يجعل محجوز الضمان للعقد سالبًا ({remaining}) — "
            "راجع مستندات صرف المحجوز واعكس الصرف اللازم أولًا."
        )
    # تاريخ العكس = يوم العكس الفعلي (لا تاريخ الشهادة، ولا يوم يناسب
    # السيستم): نمرّره صريحًا لأن reverse_journal بلا تاريخ صريح ينقل
    # العكس بصمت إلى أول يوم مفتوح (سلوك مقصود لمسار الفواتير — بند ١٤)،
    # وعكس الشهادة يجب أن يقع يوم العكس أو يُرفض، لا أن يظهر في شهر آخر.
    reversal_date = max(clock_today(), certificate.certificate_date)
    reverse_journal(certificate.journal_entry, created_by=actor, entry_date=reversal_date)
    certificate.status = SubcontractorCertificate.Status.REVERSED
    certificate.save(update_fields=("status",))
    log_action(
        user=actor,
        company=company,
        action="reverse",
        resource_type="subcontractor_certificate",
        object_id=certificate.pk,
        branch=certificate.contract.project.branch,
        label=certificate.display_number,
        details={"amount": str(certificate.amount), "retention": str(certificate.retention_amount)},
    )
    return certificate


@transaction.atomic
@audited(
    action="create",
    resource_type="subcontractor_payment",
    document=SubcontractorPayment,
    fields=SUBCONTRACTOR_PAYMENT_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
    details=subcontractor_payment_created,
)
def create_subcontractor_payment(
    *,
    company,
    branch,
    contract,
    treasury_account,
    payment_date,
    amount,
    retention_held=Decimal("0"),
    notes="",
    user=None,
    certificate=None,
    branch_scope=None,
) -> SubcontractorPayment:
    """دفعة لمقاول باطن عبر الخزينة — مرفوضة عند تجاوز المستحق أو عدم كفاية
    الرصيد. بلا شهادة: القيد مدين تكاليف المشاريع (6300) بالمعتمَد /
    دائن الخزينة بالنقدي + دائن محجوز ضمان مقاولي الباطن (2300)
    بالمحجوز؛ لأن الاعتماد لا ينشئ ذمة دائنة سابقة — التكلفة تُعترف
    بها عند الدفع. مع شهادة معتمَدة: التكلفة معترف بها أصلًا بقيد
    الاستحقاق، فالدفعة تسدّد الذمة (مدين 2000) والمحجوز يُنقل من
    الذمة إلى محجوز الضمان (مدين 2000 / دائن 2300) — بلا ازدواج."""
    amount = _money(amount)
    retention_held = _money(retention_held)
    if contract.company_id != company.pk:
        raise ValueError("العقد لا ينتمي إلى هذه الشركة.")
    _require_company(company, branch, "فرع الدفعة")
    _require_company(company, treasury_account, "حساب خزينة الدفعة")
    # خزينة الدفعة من فرع الدفعة، والدفعة من فرع مشروع العقد: خزينة فرع
    # آخر كانت تصرف من فرع وتقيّد التكلفة على مشروع فرع آخر.
    _require_treasury_branch(treasury_account, branch, "حساب خزينة الدفعة")
    _require_project_branch(branch, contract.project, "فرع الدفعة")
    # branch_scope: فرع المستخدم المحدود بفرع — دفعة على فرع آخر خارج
    # نطاقه تُرفض حتى لو عرف رقم الفرع وأرسله.
    _require_branch_scope(branch, branch_scope, "دفعة مقاول الباطن")
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    if retention_held < 0:
        raise ValueError("المحجوز لا يمكن أن يكون سالبًا.")
    payment_date = assert_not_future(payment_date, label="تاريخ دفعة مقاول الباطن")
    certified = amount + retention_held
    # التزامن: قفل صف العقد أولًا ثم صف الشهادة (إن وُجدت) — وبنفس
    # الترتيب في الاعتماد، فلا جمود متبادل. كل فحوص المستحق/المتبقي
    # بعد القفلين تقرأ صفوفًا محدَّثة، فلا تتجاوز دفعتان متزامنتان
    # الشهادة أو العقد.
    locked_contract = (
        SubcontractorContract.objects.select_for_update().select_related("subcontractor").get(pk=contract.pk)
    )
    if locked_contract.status != SubcontractorContract.Status.ACTIVE:
        raise ValueError("لا يمكن الدفع على عقد مقاول باطن غير ساري.")
    if certificate is not None:
        locked_certificate = SubcontractorCertificate.objects.select_for_update().get(pk=certificate.pk)
        if locked_certificate.contract_id != locked_contract.pk:
            raise ValueError("الشهادة لا تنتمي إلى هذا العقد.")
        if locked_certificate.status != SubcontractorCertificate.Status.APPROVED:
            raise ValueError("لا يمكن الدفع على شهادة غير معتمَدة.")
        if retention_held > 0 and (locked_certificate.retention_amount or Decimal("0")) > 0:
            raise ValueError("محجوز الشهادة احتُجز عند اعتمادها — ادفع الصافي فقط بلا محجوز إضافي.")
        remaining = _money(certificate_net_payable(locked_certificate) - certificate_paid_total(locked_certificate))
        if certified > remaining:
            raise ValueError(f"المبلغ المعتمَد ({certified}) يتجاوز المتبقي من الشهادة ({remaining}).")
        counterpart = supplier_control_account(company)
        retention_debit = supplier_control_account(company)
    else:
        # عقد له شهادات معتمدة: الدفع عليه بلا شهادة كان يسقَّف بقيمة العقد
        # وحدها (بلا ضريبة/خصم/محجوز) فيرفض ذمة صحيحة، أو يسمح بدفع يزيد
        # على الذمة. السقف الصحيح هو صافي الشهادة، فيُطلب اختيارها.
        has_certificates = SubcontractorCertificate.objects.filter(
            contract=locked_contract, status=SubcontractorCertificate.Status.APPROVED
        ).exists()
        if has_certificates:
            raise ValueError(
                "هذا العقد له شهادات معتمدة — ادفع على الشهادة (اختر الشهادة) لا على العقد، "
                "فسقف الدفعة هو صافي الشهادة: أعمال + ضريبة − خصم منبع − محجوز."
            )
        outstanding = subcontractor_outstanding(company, locked_contract)
        if certified > outstanding:
            raise ValueError(f"المبلغ المعتمَد ({certified}) يتجاوز المستحق للعقد ({outstanding}).")
        counterpart = project_cost_account(company)
        retention_debit = project_cost_account(company)
    assert_posting_date_order(
        company,
        SubcontractorPayment,
        "payment_date",
        payment_date,
        posted_q=Q(status=SubcontractorPayment.Status.POSTED),
        label="دفعة مقاول باطن",
    )
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=payment_date,
        counterpart_account=counterpart,
        description=f"دفعة لمقاول الباطن {contract.subcontractor.name} — عقد {document_label(contract)}",
        created_by=user,
        branch=branch,
    )
    if retention_held > 0:
        accounts = _accounts(company)
        post_journal(
            company=company,
            entry_date=payment_date,
            description=f"محجوز ضمان من دفعة مقاول الباطن — عقد {document_label(contract)}",
            lines=[
                {"account": retention_debit, "debit": retention_held, "credit": Decimal("0")},
                {"account": accounts["retention_payable"], "debit": Decimal("0"), "credit": retention_held},
            ],
            source_type="subcontractor_payment_retention",
            created_by=user,
            branch=branch,
        )
    payment = SubcontractorPayment.objects.create(
        company=company,
        branch=branch,
        contract=contract,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        certificate=certificate,
        number=_next_number(company, "subcontractor_payment_counter", "SCP"),
        payment_date=payment_date,
        amount=amount,
        retention_held=retention_held,
        notes=notes,
        created_by=user,
    )
    return payment


def subcontractor_retention_held(contract) -> Decimal:
    """المحجوز القائم لمقاول الباطن: المحتجز عند الاعتماد وعند الدفع − المصروف."""
    from django.db.models import Sum

    from .models import SubcontractorCertificate, SubcontractorPayment, SubcontractorRetentionRelease

    certified = SubcontractorCertificate.objects.filter(
        contract=contract, status=SubcontractorCertificate.Status.APPROVED
    ).aggregate(total=Sum("retention_amount"))["total"] or Decimal("0")
    held_on_payment = SubcontractorPayment.objects.filter(
        contract=contract, status=SubcontractorPayment.Status.POSTED
    ).aggregate(total=Sum("retention_held"))["total"] or Decimal("0")
    # الصرف المعكوس لا يستهلك المحجوز: عكسه يرجّع المبلغ للرصيد المتاح.
    # يُستبعد بحالتين: عكس المستند نفسه (status=REVERSED)، وعكس حركة
    # الخزينة من مسارها العام (قيدها غير فعّال) — وإلا بقي المبلغ مخصومًا
    # من المتاح رغم رجوعه في الأستاذ.
    released = SubcontractorRetentionRelease.objects.filter(
        contract=contract, status=SubcontractorRetentionRelease.Status.POSTED
    ).filter(effective_linked_journal_q("treasury_transaction__journal_entry")).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    return _money(certified + held_on_payment - released)


@transaction.atomic
def release_subcontractor_retention(
    *,
    company,
    contract,
    treasury_account,
    release_date,
    amount,
    notes="",
    user=None,
    branch_scope=None,
) -> "SubcontractorRetentionRelease":
    """صرف محجوز ضمان مقاول باطن: مدين 2300 / دائن الخزينة.

    المحجوز يُحتجز على 2300 ولا يصرفه شيء، فيبقى التزامًا دائمًا في الدفاتر
    بعد انتهاء فترة الضمان. السقف هو المحتجز القائم للعقد (شهادات معتمدة
    + محجوز الدفعات − ما صُرف سابقًا)، والدفع يمرّ على الخزينة بضوابطها.
    """
    from .models import SubcontractorContract, SubcontractorRetentionRelease

    amount = _money(amount)
    if contract.company_id != company.pk:
        raise ValueError("العقد لا ينتمي إلى هذه الشركة.")
    _require_company(company, treasury_account, "حساب خزينة صرف المحجوز")
    _require_project_branch(contract.project.branch, contract.project, "فرع صرف المحجوز")
    _require_treasury_branch(treasury_account, contract.project.branch, "حساب خزينة صرف المحجوز")
    _require_branch_scope(contract.project.branch, branch_scope, "صرف محجوز مقاول الباطن")
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    locked_contract = (
        SubcontractorContract.objects.select_for_update().select_related("subcontractor").get(pk=contract.pk)
    )
    if locked_contract.status not in (
        SubcontractorContract.Status.ACTIVE,
        SubcontractorContract.Status.COMPLETED,
    ):
        raise ValueError("لا يمكن صرف المحجوز على عقد ملغى أو مسودة.")
    held = subcontractor_retention_held(locked_contract)
    if amount > held:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المحجوز القائم للعقد ({held}).")
    # المستند بلا فرع يسقط على قيد NOT NULL برسالة 500؛ الرفض المفهوم أولى.
    if locked_contract.project.branch_id is None:
        raise ValueError("مشروع العقد بلا فرع — حدّد فرع المشروع قبل صرف المحجوز.")
    # صرف بتاريخ مستقبلي يُقيّد نقدية والتزامًا في فترة لم تحدث.
    release_date = assert_not_future(release_date, label="تاريخ صرف محجوز مقاول الباطن")
    assert_posting_date_order(
        company,
        SubcontractorRetentionRelease,
        "release_date",
        release_date,
        posted_q=Q(),
        label="صرف محجوز مقاول باطن",
    )
    accounts = _accounts(company)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=release_date,
        counterpart_account=accounts["retention_payable"],
        description=f"صرف محجوز ضمان مقاول الباطن {locked_contract.subcontractor.name} — عقد {document_label(locked_contract)}",
        created_by=user,
        branch=locked_contract.project.branch,
    )
    release = SubcontractorRetentionRelease.objects.create(
        company=company,
        branch=locked_contract.project.branch,
        contract=locked_contract,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        number=_next_number(company, "subcontractor_retention_release_counter", "SCR"),
        release_date=release_date,
        amount=amount,
        notes=notes,
        created_by=user,
    )
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="subcontractor_retention_release",
        object_id=release.pk,
        label=release.display_number,
        details={
            "contract": document_label(locked_contract),
            "amount": str(amount),
            "treasury_transaction": txn.pk,
        },
    )
    return release


def _assert_payment_retention_can_be_reversed(payment):
    """The contract's retention is pooled. A backdated reversal must leave it funded at every date."""
    if payment.retention_held <= 0:
        return

    from collections import defaultdict

    from .models import SubcontractorRetentionRelease

    releases = list(
        SubcontractorRetentionRelease.objects.filter(
            contract_id=payment.contract_id,
            status=SubcontractorRetentionRelease.Status.POSTED,
        )
        .filter(effective_linked_journal_q("treasury_transaction__journal_entry"))
        .order_by("release_date", "pk")
    )
    if not releases:
        return
    movements = defaultdict(lambda: Decimal("0"))
    for date, amount in SubcontractorCertificate.objects.filter(
        contract_id=payment.contract_id,
        status=SubcontractorCertificate.Status.APPROVED,
        retention_amount__gt=0,
    ).values_list("certificate_date", "retention_amount"):
        movements[date] += amount
    for date, amount in (
        SubcontractorPayment.objects.filter(
            contract_id=payment.contract_id,
            status=SubcontractorPayment.Status.POSTED,
            retention_held__gt=0,
        )
        .exclude(pk=payment.pk)
        .values_list("payment_date", "retention_held")
    ):
        movements[date] += amount
    for release in releases:
        movements[release.release_date] -= release.amount
    movements[payment.payment_date] += Decimal("0")
    balance = Decimal("0")
    for date, change in sorted(movements.items()):
        balance += change
        if date >= payment.payment_date and balance < 0:
            relevant = [release.display_number for release in releases if release.release_date <= date]
            raise ValueError(
                f"عكس الدفعة يجعل محجوز الضمان للعقد سالبًا بتاريخ {fmt_date_ar(date)}. "
                f"راجع مستندات صرف المحجوز ({'، '.join(relevant)}) واعكس الصرف اللازم أولًا."
            )


@transaction.atomic
@audited(
    action="reverse",
    resource_type="subcontractor_payment",
    document=SubcontractorPayment,
    source="payment_id",
    fields=SUBCONTRACTOR_PAYMENT_AUDIT_FIELDS,
    label_field="number",
    details=subcontractor_payment_reversed,
)
def reverse_subcontractor_payment(payment_id, *, company, actor=None, branch_scope=None) -> SubcontractorPayment:
    """عكس دفعة مقاول باطن: حركة خزينة عكسية (قبض) + عكس قيد المحجوز
    إن وُجد — بلا حذف."""
    # Same lock as posting a payment or releasing retention: the balance
    # check and the reversal must serialize with other changes to this contract.
    contract_id = (
        SubcontractorPayment.objects.filter(pk=payment_id, company=company)
        .values_list("contract_id", flat=True)
        .first()
    )
    if contract_id is not None:
        SubcontractorContract.objects.select_for_update().filter(pk=contract_id, company=company).first()
    payment = (
        SubcontractorPayment.objects.select_for_update(of=("self",))
        .select_related(
            "company",
            "contract",
            "treasury_account",
        )
        .get(pk=payment_id, company=company)
    )
    _assert_payment_documents(payment, company)
    _require_branch_scope(payment.branch, branch_scope, "دفعة مقاول الباطن")
    if payment.status != SubcontractorPayment.Status.POSTED:
        raise ValueError("لا يوجد دفعة مرحّلة لعكسها.")
    txn = payment.treasury_transaction
    if txn is None or txn.journal_entry.status != "POSTED":
        raise ValueError("الدفعة مرتبطة بقيد غير مرحّل؛ راجع المستندات.")
    # تاريخ العكس = يوم العكس الفعلي لا تاريخ الأصل (سياسة reverse_journal:
    # العكس يقع في فترته ويُلغي أثر الأصل، ولا يُحبس في فترة الأصل المقفلة
    # فيصبح المستند غير قابل للعكس للأبد). ولا يسبق تاريخ الأصل.
    reversal_date = max(payment.payment_date, clock_today())
    _assert_payment_retention_can_be_reversed(payment)
    # دفعة مرتبطة بشهادة سدّدت ذمة (2000)؛ دفعة بلا شهادة اعترفت
    # بتكلفة (6300) — العكس يعكس الطرف نفسه.
    counterpart = (
        supplier_control_account(payment.company) if payment.certificate_id else project_cost_account(payment.company)
    )
    counter = post_treasury_transaction(
        company=payment.company,
        treasury_account=payment.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=payment.amount,
        transaction_date=reversal_date,
        description=f"عكس دفعة مقاول باطن {document_label(payment)} بتاريخ {fmt_date_ar(reversal_date)}",
        counterpart_account=counterpart,
        created_by=actor,
        # نفس فرع المستند الأصلي: قيد عكس بلا فرع يجعل تقارير الفرع
        # تختلف عن الشركة رغم توازنها.
        branch=payment.branch,
    )
    if payment.retention_held > 0:
        accounts = _accounts(payment.company)
        post_journal(
            company=payment.company,
            entry_date=reversal_date,
            description=f"عكس محجوز ضمان دفعة مقاول الباطن {document_label(payment)} بتاريخ {fmt_date_ar(reversal_date)}",
            lines=[
                {
                    "account": accounts["retention_payable"],
                    "debit": payment.retention_held,
                    "credit": Decimal("0"),
                },
                {
                    "account": counterpart,
                    "debit": Decimal("0"),
                    "credit": payment.retention_held,
                },
            ],
            source_type="subcontractor_payment_retention_reversal",
            created_by=actor,
            branch=payment.branch,
        )
    payment.reversal_transaction = counter
    payment.status = SubcontractorPayment.Status.REVERSED
    payment.save(update_fields=("reversal_transaction", "status"))
    return payment


@transaction.atomic
def reverse_subcontractor_retention_release(release_id, *, company, actor=None, branch_scope=None):
    """عكس صرف محجوز مقاول باطن: قبض خزينة مقابل 2300 يعيد المبلغ
    للرصيد المحتجز، والمستند يصبح REVERSED فلا يستهلك المحجوز.

    بلا هذا العكس كان صرف المحجوز نهائيًا: خطأ في المبلغ أو في العقد
    يترك 2300 ناقصًا إلى الأبد وبلا مستند يصحّحه. الأصل يبقى محفوظًا
    وقيد العكس يلغي أثره في الأستاذ.
    """
    from .models import SubcontractorRetentionRelease

    release = (
        SubcontractorRetentionRelease.objects.select_for_update()
        .select_related("contract__project", "treasury_account")
        .get(pk=release_id, company=company)
    )
    _require_branch_scope(release.branch, branch_scope, "عكس صرف محجوز مقاول الباطن")
    if release.status != SubcontractorRetentionRelease.Status.POSTED:
        raise ValueError("صرف المحجوز معكوس بالفعل — لا يُعكس مرتين.")
    txn = release.treasury_transaction
    if txn is None or txn.journal_entry_id is None or txn.journal_entry.status != "POSTED":
        raise ValueError("صرف المحجوز مرتبط بقيد غير مرحّل — راجع المستند قبل العكس.")
    accounts = _accounts(company)
    # تاريخ العكس = يوم العكس الفعلي، لا تاريخ الصرف الأصلي: تأريخه بالأصل
    # يحبس العكس في فترة مقفلة فيصبح الصرف غير قابل للعكس للأبد.
    reversal_date = max(release.release_date, clock_today())
    counter = post_treasury_transaction(
        company=company,
        treasury_account=release.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=release.amount,
        transaction_date=reversal_date,
        description=(
            f"عكس صرف محجوز ضمان مقاول الباطن {release.contract.subcontractor.name} "
            f"— {release.display_number} بتاريخ {fmt_date_ar(reversal_date)}"
        ),
        counterpart_account=accounts["retention_payable"],
        created_by=actor,
        branch=release.branch,
    )
    release.reversal_transaction = counter
    release.status = SubcontractorRetentionRelease.Status.REVERSED
    release.save(update_fields=("reversal_transaction", "status"))
    log_action(
        user=actor,
        company=company,
        action="reverse",
        resource_type="subcontractor_retention_release",
        object_id=release.pk,
        branch=release.branch,
        label=release.display_number,
        details={"amount": str(release.amount), "reversal_transaction": counter.pk},
    )
    return release


# ---------------------------------------------------------------------------
# المستخلصات
# ---------------------------------------------------------------------------


def late_penalty_for(contract, as_of):
    """غرامة تأخير العقد حتى تاريخ (M-019).

    الأيام = من تاريخ التسليم المتفق عليه (end_date) إلى التسليم الفعلي
    (actual_delivery_date) أو `as_of` إن لم يُسجَّل. النسبة يومية من قيمة
    العقد، والسقف نسبة من قيمته. بلا تاريخ تسليم متفق عليه أو بلا تأخير
    → صفر.
    """
    if contract is None or contract.end_date is None:
        return {"days": 0, "amount": Decimal("0"), "rate": Decimal("0"), "cap": Decimal("0"), "capped": False}
    # التسليم الفعلي المسجَّل لا يُلغي تاريخ المستخلص: مستخلص بتاريخ أقدم
    # من التسليم يُحسب على تاريخه هو، لا على أيام تأخير لم تقع بعد.
    delivered = as_of
    if contract.actual_delivery_date is not None:
        delivered = min(contract.actual_delivery_date, as_of) if as_of is not None else contract.actual_delivery_date
    if delivered is None or delivered <= contract.end_date:
        return {"days": 0, "amount": Decimal("0"), "rate": Decimal("0"), "cap": Decimal("0"), "capped": False}
    days = (delivered - contract.end_date).days
    rate = contract.late_penalty_rate or Decimal("0")
    cap_pct = contract.late_penalty_cap_pct or Decimal("0")
    contract_amount = _money(contract.amount or Decimal("0"))
    raw = _money(contract_amount * rate * days / Decimal("100"))
    cap = _money(contract_amount * cap_pct / Decimal("100"))
    amount = raw if raw <= cap else cap
    return {
        "days": days,
        "amount": amount,
        "rate": rate,
        "cap": cap,
        "capped": raw > cap,
        "raw": raw,
    }


def late_penalty_deducted(contract, *, exclude_billing=None) -> Decimal:
    """ما خُصم فعلًا من غرامة تأخير العقد: مستخلصات معتمدة/مدفوعة + تسويات.

    المخصوم يُقرأ من `late_penalty_amount` المحفوظة على المستخلصات
    المعتمدة (لا يُعاد حسابها بتغيّر شروط العقد لاحقًا) ومن تسويات
    الغرامة المرحّلة.
    """
    if contract is None:
        return Decimal("0.00")
    billings = ProgressBilling.objects.filter(
        contract=contract,
        status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
    )
    if exclude_billing is not None and getattr(exclude_billing, "pk", None) is not None:
        billings = billings.exclude(pk=exclude_billing.pk)
    from_billings = billings.aggregate(total=Sum("late_penalty_amount"))["total"] or Decimal("0")
    from_settlements = ContractPenaltySettlement.objects.filter(
        contract=contract,
        status=ContractPenaltySettlement.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return _money(Decimal(from_billings) + Decimal(from_settlements))


def late_penalty_outstanding(contract, as_of, *, exclude_billing=None) -> dict:
    """غرامة التأخير المستحقة حتى تاريخ = التراكمي − المخصوم سابقًا.

    التراكمي في `late_penalty_for` يُحسب من `end_date` إلى التسليم الفعلي
    أو `as_of`، فبلا طرح المخصوم كان كل مستخلص بعد التسليم يُخصم الغرامة
    كلها مرة أخرى. الفرق هو ما يُخصم الآن، والباقي يظهر كـ`due`.
    """
    info = late_penalty_for(contract, as_of)
    deducted = late_penalty_deducted(contract, exclude_billing=exclude_billing)
    due = _money(info["amount"] - deducted)
    if due < 0:
        due = Decimal("0.00")
    return {**info, "deducted": deducted, "due": due}


def billing_gross(billing: ProgressBilling) -> Decimal:
    """إجمالي المستخلص من سطوره."""
    total = sum((line.amount for line in billing.lines.all()), Decimal("0"))
    return _money(total)


def billing_collected(billing: ProgressBilling) -> Decimal:
    total = BillingCollection.objects.filter(
        billing=billing,
        status=BillingCollection.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return _money(total)


def retention_released(billing: ProgressBilling) -> Decimal:
    total = RetentionRelease.objects.filter(
        billing=billing,
        status=RetentionRelease.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return _money(total)


def billing_collectible(billing: ProgressBilling) -> Decimal:
    """القابل للتحصيل الآن = الصافي + المحجوز المُفرَج عنه."""
    return _money(billing.net_amount + retention_released(billing))


def billing_outstanding(billing: ProgressBilling) -> Decimal:
    return _money(billing_collectible(billing) - billing_collected(billing))


def retention_remaining(billing: ProgressBilling) -> Decimal:
    return _money(billing.retention_amount - retention_released(billing))


def _executed_qty_other(billing: ProgressBilling, boq_item) -> Decimal:
    """الكميات المنفَّذة من هذا البند في مستخلصات أخرى (مقدَّمة/معتمَدة/مدفوعة)."""
    total = BillingLine.objects.filter(
        boq_item=boq_item,
        billing__project=billing.project,
        billing__status__in=BILLING_FINAL_STATUSES,
    ).exclude(billing=billing).aggregate(total=Sum("executed_quantity"))["total"] or Decimal("0")
    return total


def _executed_qty_blockers(billing: ProgressBilling, boq_item) -> str:
    """المستندات الأخرى التي حجزت كمية من البند — تُسمّى في رسالة الرفض.

    الحجز نفسه مقصود (مستخلص مقدَّم غير معتمَد يحجز كميته فلا يُعتمد
    مستخلصان معًا فوق كمية المقايسة)، لكن الرسالة كانت تقول «تتجاوز» بلا
    اسم المستند الحاجز، فيبحث المستخدم عن السبب بلا دليل ويظن أن الكمية
    المعتمدة كلها من مستند واحد. الرسالة الآن تسمّي كل مستند وكميته وحالته.
    """
    rows = (
        BillingLine.objects.filter(
            boq_item=boq_item,
            billing__project=billing.project,
            billing__status__in=BILLING_FINAL_STATUSES,
        )
        .exclude(billing=billing)
        .values("billing__number", "billing__status")
        .annotate(qty=Sum("executed_quantity"))
        .order_by("billing__number")
    )
    return "، ".join(
        f"{row['billing__number']} ({_money(row['qty'])}، {ProgressBilling.Status(row['billing__status']).label})"
        for row in rows
    )


@audited(
    action="update",
    resource_type="progress_billing",
    document=ProgressBilling,
    source="billing",
    fields=BILLING_AUDIT_FIELDS,
    label_field="number",
    details=adjustments_applied,
)
@transaction.atomic
def apply_billing_adjustments(billing, adjustments=None):
    """تطبيق بنود العميل على مستخلص مسودة كلقطات.

    adjustments=None: البنود الافتراضية النشطة لعميل المشروع.
    قائمة صريحة [{item, amount?}]: المحدد فقط، وفارغة تعني بلا بنود.

    تُقفل صف المستخلص قبل الحذف وإعادة الإنشاء: تعديلان متزامنان
    كانا يحذفان بنود بعضهما وينتجان لقطات مختلطة.
    """
    billing = ProgressBilling.objects.select_for_update().get(pk=billing.pk)
    if billing.status != ProgressBilling.Status.DRAFT:
        raise ValueError("لا يمكن تعديل بنود مستخلص غير مسودة.")
    client_id = billing.project.client_id
    gross = billing_gross(billing)
    if adjustments is None:
        if client_id is None:
            billing.adjustments.all().delete()
            return []
        items = list(
            ContractingInvoiceAdjustmentItem.objects.filter(
                company=billing.company,
                customer_id=client_id,
                is_active=True,
                apply_by_default=True,
                account__company=billing.company,
                account__is_active=True,
            ).order_by("sort_order", "id")
        )
        chosen = [(item, None) for item in items]
    else:
        chosen = []
        seen = set()
        for entry in adjustments:
            item_id = entry.get("item") if isinstance(entry, dict) else entry
            if item_id in seen:
                raise ValueError("بند مكرر في المستخلص.")
            seen.add(item_id)
            item = ContractingInvoiceAdjustmentItem.objects.filter(
                pk=item_id,
                company=billing.company,
                customer_id=client_id,
                is_active=True,
                account__company=billing.company,
                account__is_active=True,
            ).first()
            if item is None:
                raise ValueError("بند لا يخص عميل المشروع أو حسابه تابع لشركة أخرى أو غير نشط.")
            chosen.append((item, entry.get("amount") if isinstance(entry, dict) else None))
    # التحقق من كل المبالغ قبل حذف اللقطات الحالية: مبلغ غير رقمي
    # (abc) أو سالب يُرفض برسالة واضحة ولا يترك المستخلص بلا بنود.
    prepared = []
    for item, override in chosen:
        assert_billing_adjustment_account(item.account, kind=item.kind)
        if override is not None:
            if isinstance(override, bool):
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
            try:
                amount = _money(override)
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.") from exc
            if not amount.is_finite():
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
        elif item.calc_type == ContractingInvoiceAdjustmentItem.CalcType.PERCENT:
            amount = _money(gross * item.value / Decimal("100"))
        else:
            amount = _money(item.value)
        if amount < 0:
            raise ValueError("مبلغ البند لا يكون سالبًا.")
        prepared.append((item, amount))
    billing.adjustments.all().delete()
    created = []
    for item, amount in prepared:
        created.append(
            ContractingInvoiceAdjustment.objects.create(
                billing=billing,
                item=item,
                name=item.name,
                kind=item.kind,
                amount=amount,
                account=item.account,
                tax_rate=item.tax_rate,
            )
        )
    return created


@transaction.atomic
@audited(
    action="submit",
    resource_type="progress_billing",
    document=ProgressBilling,
    source="billing_id",
    fields=BILLING_AUDIT_FIELDS,
    label_field="number",
)
def submit_billing(billing_id, *, company, actor=None, branch_scope=None) -> ProgressBilling:
    """تقديم مستخلص: الشركة إلزامية والمستند يُجلب بها مع معرّفه.

    بلا شرط الشركة كان معرّف مستخلص شركة «ب» يُقدَّم من «أ» بلا فحص.
    """
    billing = (
        ProgressBilling.objects.select_for_update(of=("self",))
        .select_related("project", "contract")
        .get(pk=billing_id, company=company)
    )
    _assert_billing_documents(billing, company)
    assert_project_open_for_posting(billing.project, label="مستخلص")
    _require_branch_scope(billing.project.branch, branch_scope, "المستخلص")
    if billing.status != ProgressBilling.Status.DRAFT:
        raise ValueError("لا يمكن تقديم مستخلص ليس مسودة.")
    if not billing.lines.exists():
        raise ValueError("المستخلص بلا سطور — أضف كميات منفَّذة أولًا.")
    assert_posting_date_order(
        company,
        ProgressBilling,
        "billing_date",
        billing.billing_date,
        posted_q=Q(status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID)),
        label="مستخلص",
        exclude_pk=billing.pk,
    )
    _assign_number_shared(billing, "billing_counter", "BILL")
    billing.status = ProgressBilling.Status.SUBMITTED
    billing.save(update_fields=("number", "status"))
    return billing


@transaction.atomic
@audited(
    action="cancel",
    resource_type="progress_billing",
    document=ProgressBilling,
    source="billing_id",
    fields=BILLING_AUDIT_FIELDS,
    label_field="number",
)
def cancel_billing(billing_id, *, company, actor=None, branch_scope=None) -> ProgressBilling:
    """إلغاء مستخلص مسودة أو مقدَّم (بلا قيد مرحّل) — مسار نجاة قبل الاعتماد.

    مستخلص «مقدَّم» بلا اعتماد لم يكن له أي مخرج: الحذف للمسودة فقط،
    والعكس للمعتمَد فقط. فيبقى المستند عالقًا **ويمنع إقفال السنة**
    (الموانع تعدّ المسودة والمقدَّم). الإلغاء يحوّل الحالة إلى «معكوس»
    بلا قيد عكسي (لا قيد أصلًا) فيخرج من موانع الإقفال ويبقى المستند
    وأثره في سجل التدقيق.
    """
    billing = (
        ProgressBilling.objects.select_for_update(of=("self",))
        .select_related("project", "contract", "journal_entry")
        .get(pk=billing_id, company=company)
    )
    _require_company(company, billing.project, "مشروع المستخلص")
    _require_branch_scope(billing.project.branch, branch_scope, "المستخلص")
    if billing.status not in (ProgressBilling.Status.DRAFT, ProgressBilling.Status.SUBMITTED):
        raise ValueError("لا يمكن إلغاء مستخلص معتمَد أو مدفوع — اعكسه بقيد عكسي.")
    if billing.journal_entry_id is not None:
        raise ValueError("المستخلص له قيد مرحّل — اعكسه بقيد عكسي بدل الإلغاء.")
    if billing_collected(billing) > 0 or retention_released(billing) > 0:
        raise ValueError("المستخلص عليه تحصيل أو إفراج محجوز — اعكسهما أولًا.")
    billing.status = ProgressBilling.Status.REVERSED
    billing.save(update_fields=("status",))
    return billing


def _recover_contract_advances(billing: ProgressBilling, *, executed, gross, net, retention, actor=None):
    """استرداد الدفعات المقدمة على العقد داخل قيد المستخلص: مدين 2140 / دائن 1100.

    - النسبة: نسبة كل دفعة × قيمة المنفَّذ، وكل دفعة تستهلك حصتها وحدها
      (دفعة بنسبة 0% لا تستهلك حصة دفعة أخرى).
    - الختامي: مجموع المعتمد + قيمة المنفَّذ (قبل الغرامة) بلغ قيمة العقد
      ⇒ يُسترد المتبقي كله، فلا يبقى رصيد عالق في 2140.
    - السقف: المتبقي من الدفعات، والصافي + المحجوز في الختامي: ما زاد على
      الصافي يُخصم من المحجوز في نفس القيد (retention_reduction).
    """
    if billing.contract_id is None:
        return [], Decimal("0.00")
    contract = billing.contract
    # NC-1 (دفعة ٣): الاسترداد مقصور على دفعات قُبضت في تاريخ
    # المستخلص أو قبله — مقدمة ديسمبر لا تُسترد في مستخلص يناير
    # فيصير 2140 مدينًا قبل وجود الالتزام.
    advances = list(
        ContractAdvance.objects.select_for_update()
        .filter(
            contract=contract,
            status=ContractAdvance.Status.POSTED,
            advance_date__lte=billing.billing_date,
        )
        .order_by("advance_date", "pk")
    )
    if not advances:
        return [], Decimal("0.00")
    remaining_total = _money(sum((advance.remaining_amount for advance in advances), Decimal("0")))
    if remaining_total <= 0:
        return [], Decimal("0.00")
    net = _money(max(net, Decimal("0")))
    retention = _money(max(retention, Decimal("0")))
    capacity = _money(net + retention)
    if capacity <= 0:
        return [], Decimal("0.00")
    contract_amount = _money(contract.amount or Decimal("0"))
    # المنفَّذ التراكمي قبل هذا المستخلص = مجموع سطور المستخلصات المعتمدة،
    # لا مجموع `amount` المحفوظ بعد الغرامة: الغرامة تخفض amount ولا تنقص
    # العمل المنفَّذ، فبالمقارنة بـamount كان المستخلص الختامي لا يُعرف
    # ويبقى رصيد عالق في 2140.
    approved_before = BillingLine.objects.filter(
        billing__contract=contract,
        billing__status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
    ).exclude(billing=billing).aggregate(total=Sum(F("executed_quantity") * F("unit_price")))["total"] or Decimal("0")
    # الختامي يُقاس بقيمة المنفَّذ قبل الغرامة: الغرامة تخفض الإيراد لا
    # العمل المنفَّذ، وبقياسه بعدها كان يبقى رصيد في 2140 بعد آخر مستخلص.
    is_final = contract_amount > 0 and _money(Decimal(approved_before) + executed) >= contract_amount
    allocations = []
    left = capacity
    for advance in advances:
        if left <= 0:
            break
        share = advance.remaining_amount
        if not is_final:
            rate = advance.recovery_rate or Decimal("0")
            if rate <= 0:
                continue
            share = min(share, _money(gross * rate / Decimal("100")))
        take = _money(min(share, left))
        if take <= 0:
            continue
        allocations.append((advance, take))
        left = _money(left - take)
    total = _money(sum((take for _advance, take in allocations), Decimal("0")))
    if total <= 0:
        return [], Decimal("0.00")
    retention_reduction = _money(max(total - net, Decimal("0")))
    recoveries = [
        ContractAdvanceRecovery.objects.create(
            advance=advance,
            billing=billing,
            amount=take,
            recovery_date=billing.billing_date,
            status=ContractAdvanceRecovery.Status.POSTED,
            created_by=actor,
        )
        for advance, take in allocations
    ]
    return recoveries, retention_reduction


@transaction.atomic
@audited(
    action="approve",
    resource_type="progress_billing",
    document=ProgressBilling,
    source="billing_id",
    fields=BILLING_AUDIT_FIELDS,
    label_field="number",
    details=billing_approved,
)
def approve_billing(billing_id, *, company, actor=None, branch_scope=None) -> ProgressBilling:
    """اعتماد مستخلص وترحيل قيده: مدين 1100 بالصافي + مدين 1310 بالمحجوز /
    دائن 4300 بالإجمالي. يرفض تجاوز كمية المقايسة في أي بند.

    الشركة إلزامية: المستند يُجلب بمعرّفه وشركته معًا، وكل مستند
    مرتبط به (المشروع، العقد، بنود المقايسة، حسابات بنود الإضافة)
    يُفحص أنه من الشركة نفسها."""
    billing = (
        ProgressBilling.objects.select_for_update(of=("self",))
        .select_related(
            "company",
            "project",
            "contract",
        )
        .get(pk=billing_id, company=company)
    )
    _assert_billing_documents(billing, company)
    assert_project_open_for_posting(billing.project, label="مستخلص")
    _require_branch_scope(billing.project.branch, branch_scope, "المستخلص")
    if billing.status not in (
        ProgressBilling.Status.DRAFT,
        ProgressBilling.Status.SUBMITTED,
    ):
        raise ValueError("لا يمكن اعتماد مستخلص في هذه الحالة.")
    assert_not_self_approval(billing.company_id, billing.created_by_id, actor)
    lines = list(billing.lines.select_related("boq_item"))
    if not lines:
        raise ValueError("المستخلص بلا سطور — أضف كميات منفَّذة أولًا.")
    if billing.contract_id is not None and billing.contract.project_id != billing.project_id:
        raise ValueError("العقد يخص مشروعًا آخر.")
    for line in lines:
        if line.boq_item.project_id != billing.project_id:
            raise ValueError("بند مقايسة يخص مشروعًا آخر.")
        _require_company(company, line.boq_item, "بند مقايسة المستخلص")
    # RISK-014: قفل بنود المقايسة قبل فحص الكمية — اعتمادان متزامنان
    # على البند نفسه يتسلسلان فلا يتجاوز مجموع المعتمد قيمة البند.
    from .models import BOQItem

    list(BOQItem.objects.select_for_update().filter(pk__in=[line.boq_item_id for line in lines]).order_by("pk"))
    if billing.retention_rate < 0 or billing.retention_rate > 100:
        raise ValueError("نسبة محجوز الضمان يجب أن تكون بين 0 و 100.")
    if billing.tax_rate < 0 or billing.tax_rate > 100:
        raise ValueError("نسبة الضريبة يجب أن تكون بين 0 و 100.")
    if (billing.wht_rate or Decimal("0")) < 0 or (billing.wht_rate or Decimal("0")) > 100:
        raise ValueError("نسبة الخصم من المنبع يجب أن تكون بين 0 و 100.")
    # تجميع سطور البند نفسه داخل المستخلص: سطران 60+60 على بند 100
    # يجب أن يُرفضا معًا ولو مرّ كل سطر وحده.
    qty_by_item = {}
    for line in lines:
        # سعر سطر المستخلص هو سعر المقايسة نفسه — لا سعر حر يتلاعب
        # بالإيراد (بند بسعر 200 لا يُحسب بـ50).
        if line.unit_price != line.boq_item.unit_price:
            raise ValueError(
                f"سعر سطر المستخلص للبند {line.boq_item.code} ({line.unit_price}) "
                f"لا يطابق سعر المقايسة ({line.boq_item.unit_price})."
            )
        if line.executed_quantity <= 0:
            raise ValueError("الكمية المنفَّذة يجب أن تكون أكبر من صفر.")
        qty_by_item[line.boq_item_id] = qty_by_item.get(line.boq_item_id, Decimal("0")) + line.executed_quantity
    seen_items = {}
    for line in lines:
        seen_items[line.boq_item_id] = line.boq_item
    for item_id, billing_qty in qty_by_item.items():
        boq_item = seen_items[item_id]
        other = _executed_qty_other(billing, boq_item)
        if other + billing_qty > boq_item.quantity:
            blockers = _executed_qty_blockers(billing, boq_item)
            raise ValueError(
                f"الكمية المنفَّذة من البند {boq_item.code} "
                f"({other + billing_qty}) تتجاوز كمية المقايسة "
                f"({boq_item.quantity})." + (f" الكمية محجوزة في مستندات أخرى: {blockers}." if blockers else "")
            )
    executed = billing_gross(billing)
    if executed <= 0:
        raise ValueError("إجمالي المستخلص يجب أن يكون أكبر من صفر.")
    # قفل صف العقد قبل أي حساب يعتمد عليه: الغرامة التراكمية والمخصوم
    # سابقًا واسترداد الدفعات المقدمة كلها على العقد، فبلا القفل هنا كان
    # اعتمدان متزامنان على بندين مختلفين يخصمان الغرامة نفسها مرتين.
    contract = None
    if billing.contract_id is not None:
        contract = Contract.objects.select_for_update().get(pk=billing.contract_id, company=company)
        billing.contract = contract
        # المحجوز يُحتجز بنسبة العقد بالضبط (مقاولات ٤): أقل يترك محجوزًا
        # غير محتجز، وأعلى (٥٠٪ على عقد ١٠٪) يحجز بلا سند عقدي. أي
        # انحراف يحتاج تعديل العقد نفسه أولًا فيبقى موثقًا.
        contract_rate = contract.retention_rate or Decimal("0")
        if billing.retention_rate != contract_rate:
            raise ValueError(
                f"نسبة محجوز الضمان في المستخلص ({billing.retention_rate}%) تخالف نسبة العقد "
                f"({contract_rate}%) — المحجوز يُحتجز بنسبة العقد بالضبط؛ عدّل النسبة أو عدّل العقد أولًا."
            )
    # M-019: غرامة التأخير بند خصم من إيراد العقد (4300)، تُحسب من شروط
    # العقد عند الاعتماد، وتُخصم قبل المحجوز والضريبة فلا تُحتسب ضريبة على
    # ما لم يستحقه المقاول. المخصوم في مستخلصات سابقة يُطرح، فلا تتكرر
    # الغرامة في كل مستخلص بعد تاريخ التسليم.
    penalty_due = late_penalty_outstanding(contract, billing.billing_date, exclude_billing=billing)["due"]
    # الغرامة لا تزيد على قيمة المنفَّذ، والباقي يبقى مستحقًا ويُخصم من
    # مستخلص لاحق أو يُسوّى بمستند مستقل. ولا تُترك بلا خصم لأنها تساوي
    # القيمة: غرامة 39,999 تُخصم و40,000 لا تُخصم كان فرقًا بلا معنى.
    penalty = _money(min(penalty_due, executed))
    gross = _money(executed - penalty)
    # سقف العقد: مجموع المستخلصات المعتمدة/المدفوعة على العقد +
    # هذا المستخلص لا يتجاوز قيمة العقد (عقد 100,000 لا يعتمد
    # مستخلصات بـ120,000). قفل صف العقد يسلّسل اعتمادين متزامنين.
    # مستخلص بلا عقد (مسموح: أعمال بلا عقد رسمي) كان يفلت من أي سقف:
    # مشروع بقيمة عقد 100,000 يقبل مستخلصات بلا عقد بـ120,000. السقف هنا
    # قيمة عقود المشروع (غير الملغاة) ومجموع منفَّذ مستخلصات المشروع كلها —
    # بلا عقد لا يوجد سقف آخر، ومشروع بلا أي عقد يبقى بلا سقف (لا رقم نقيّسه به).
    if contract is None:
        ceiling = Contract.objects.filter(project=billing.project).exclude(status=Contract.Status.CANCELLED).aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0")
        if ceiling > 0:
            project_executed = ProgressBilling.objects.filter(
                project=billing.project,
                status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
            ).exclude(pk=billing.pk).aggregate(total=Sum("amount"))["total"] or Decimal("0")
            if project_executed + executed > ceiling:
                raise ValueError(
                    f"المستخلص بلا عقد: مجموع منفَّذ مستخلصات المشروع ({project_executed + executed}) "
                    f"يتجاوز قيمة عقود المشروع ({ceiling}). اربط المستخلص بعقد أو عدّل قيمته."
                )
    if contract is not None:
        approved_total = ProgressBilling.objects.filter(
            contract=contract,
            status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
        ).exclude(pk=billing.pk).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        if approved_total + gross > contract.amount:
            raise ValueError(
                f"إجمالي المستخلصات المعتمدة على العقد ({approved_total + gross}) "
                f"يتجاوز قيمة العقد ({contract.amount})."
            )
    retention = _money(gross * billing.retention_rate / Decimal("100"))
    # مستخلص بتاريخ مستقبل يُثبت إيرادًا وذمة في فترة لم تحدث (M-021).
    billing.billing_date = assert_not_future(billing.billing_date, label="تاريخ المستخلص", today=clock_today())
    assert_posting_date_order(
        billing.company,
        ProgressBilling,
        "billing_date",
        billing.billing_date,
        posted_q=Q(status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID)),
        label="مستخلص",
        exclude_pk=billing.pk,
    )
    _assign_number_shared(billing, "billing_counter", "BILL")
    adjustments = list(billing.adjustments.select_related("account", "item"))
    for adj in adjustments:
        if adj.account.company_id != billing.company_id:
            raise ValueError("حساب بند تابع لشركة أخرى.")
        _require_company(company, adj.item, "بند إضافة/خصم المستخلص")
        if not adj.account.is_active:
            raise ValueError("حساب بند غير نشط — فعّله أو غيّر حساب البند.")
        if adj.item.customer_id != billing.project.client_id:
            raise ValueError("بنود المستخلص تخص عميلًا سابقًا للمشروع — أعد تطبيق بنود العميل الحالي.")
        assert_billing_adjustment_account(adj.account, kind=adj.kind)
    adj_total = _money(sum((a.signed_amount for a in adjustments), Decimal("0")))
    # ضريبة الإيراد على إجمالي المنفَّذ + ضريبة بنود الإضافة/الخصم
    # بإشارتها — الكل على 2100 ويدخل إقرار المخرجات.
    revenue_tax = _money(gross * billing.tax_rate / Decimal("100"))
    tax_total = _money(revenue_tax + sum((a.signed_tax for a in adjustments), Decimal("0")))
    # خصم منبع العميل على قيمة المنفَّذ بعد الغرامة (نفس أساس VAT)،
    # خارج الإيراد والضريبة: مدين 1140 ويُخصم من الصافي القابل للتحصيل.
    wht_amount = _money(gross * (billing.wht_rate or Decimal("0")) / Decimal("100"))
    net = _money(gross + adj_total + tax_total - retention - wht_amount)
    if net < 0:
        raise ValueError("صافي المستخلص بعد الخصومات سالب.")
    # الدفعات المقدمة على العقد: تُسترد بنسبة من قيمة المنفَّذ داخل قيد
    # المستخلص نفسه (مدين 2140 / دائن 1100) بسقف المتبقي منها، وفي
    # المستخلص الختامي يُسترد المتبقي كله — فلا يبقى رصيد عالق في 2140.
    advance_recoveries, retention_reduction = _recover_contract_advances(
        billing, executed=executed, gross=gross, net=net, retention=retention, actor=actor
    )
    advance_deducted = _money(sum((recovery.amount for recovery in advance_recoveries), Decimal("0")))
    # ما زاد على صافي المستخلص يُخصم من المحجوز في القيد نفسه، فيبقى
    # القيد متوازنًا ويصل 2140 إلى صفر في المستخلص الختامي.
    retention = _money(retention - retention_reduction)
    net = _money(net - advance_deducted + retention_reduction)
    accounts = _accounts(billing.company)
    journal_lines = [
        {"account": accounts["receivable"], "debit": net, "credit": Decimal("0")},
        {"account": accounts["retention_receivable"], "debit": retention, "credit": Decimal("0")},
        # الإيراد يُسجَّل بقيمة المنفَّذ، والغرامة بند خصم صريح تحته: مستخلص
        # تغطيه الغرامة كله يبقى له قيد غير صفري بدل رفض الترحيل.
        {"account": accounts["revenue"], "debit": Decimal("0"), "credit": executed},
    ]
    if penalty > 0:
        journal_lines.append({"account": accounts["revenue"], "debit": penalty, "credit": Decimal("0")})
    if advance_deducted > 0:
        journal_lines.append({"account": accounts["advance"], "debit": advance_deducted, "credit": Decimal("0")})
    if wht_amount > 0:
        journal_lines.append({"account": accounts["wht_receivable"], "debit": wht_amount, "credit": Decimal("0")})
    for adj in adjustments:
        if adj.kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION:
            journal_lines.append({"account": adj.account, "debit": Decimal("0"), "credit": adj.amount})
        else:
            journal_lines.append({"account": adj.account, "debit": adj.amount, "credit": Decimal("0")})
    if tax_total > 0:
        journal_lines.append({"account": accounts["tax"], "debit": Decimal("0"), "credit": tax_total})
    elif tax_total < 0:
        journal_lines.append({"account": accounts["tax"], "debit": -tax_total, "credit": Decimal("0")})
    entry = post_journal(
        company=billing.company,
        entry_date=billing.billing_date,
        description=f"مستخلص {document_label(billing)} — مشروع {billing.project.name}",
        lines=journal_lines,
        source_type="progress_billing",
        source_id=billing.pk,
        created_by=actor,
        branch=billing.project.branch,
    )
    billing.amount = gross
    billing.late_penalty_amount = penalty
    billing.advance_deducted = advance_deducted
    billing.retention_amount = retention
    billing.net_amount = net
    billing.adjustments_total = adj_total
    billing.tax_total = tax_total
    billing.wht_amount = wht_amount
    billing.journal_entry = entry
    billing.status = ProgressBilling.Status.APPROVED
    billing.save(
        update_fields=(
            "number",
            "amount",
            "late_penalty_amount",
            "advance_deducted",
            "retention_amount",
            "net_amount",
            "adjustments_total",
            "tax_total",
            "wht_amount",
            "journal_entry",
            "status",
        )
    )
    return billing


@transaction.atomic
@audited(
    action="reverse",
    resource_type="progress_billing",
    document=ProgressBilling,
    source="billing_id",
    fields=BILLING_AUDIT_FIELDS,
    label_field="number",
    details=billing_reversed,
)
def reverse_billing(billing_id, *, company, actor=None, branch_scope=None) -> ProgressBilling:
    """عكس مستخلص معتمَد — مرفوض إن وُجد تحصيل أو إفراج محجوز مرحّل."""
    billing = (
        ProgressBilling.objects.select_for_update(of=("self",))
        .select_related("project", "contract")
        .get(pk=billing_id, company=company)
    )
    _assert_billing_documents(billing, company)
    _require_branch_scope(billing.project.branch, branch_scope, "المستخلص")
    # قفل صف العقد: العكس يعيد حالة المقدمة والغرامة، فلا يتزامن مع اعتماد
    # مستخلص آخر على العقد نفسه يقرأ مخصومًا قديمًا.
    if billing.contract_id is not None:
        Contract.objects.select_for_update().filter(pk=billing.contract_id).first()
    if billing.status != ProgressBilling.Status.APPROVED:
        raise ValueError("لا يوجد مستخلص معتمَد لعكسه (اعكس التحصيلات أولًا).")
    if billing_collected(billing) > 0:
        raise ValueError("المستخلص عليه تحصيلات — اعكسها أولًا.")
    if retention_released(billing) > 0:
        raise ValueError("المستخلص عليه إفراج محجوز — اعكسه أولًا.")
    if billing.journal_entry is None:
        raise ValueError("المستخلص بلا قيد مرحّل.")
    # بعد تقديم إقرار القيمة المضافة لشهر المستخلص تصبح أرقام الشهر نهائية:
    # عكس المستند نفسه يجعل تقرير المستندات للشهر المقدَّم يخالف الإقرار،
    # ويحوّل ضريبة المخرجات إلى «حركة أخرى» في الشهر التالي (M-026).
    # التصحيح بعد التقديم يكون بمستند تصحيحي في فترة لاحقة، لا بعكس الأصل.
    filed = filed_vat_return_for(billing.company, billing.billing_date)
    if filed is not None:
        label = filed.period_key or f"{filed.period_start:%Y-%m}"
        raise ValueError(
            f"تاريخ المستخلص ({billing.billing_date}) داخل فترة إقرار قيمة مضافة مقدَّم ({label}) — "
            "لا يُعكس مستند إقراره نهائي. أصدر مستندًا تصحيحيًا (مستخلصًا بخصم/إضافة) بتاريخ في فترة لاحقة."
        )
    reverse_journal(billing.journal_entry, created_by=actor)
    # استرداد الدفعة المقدمة يعود للمتبقي: القيد العكسي يرجّع رصيد 2140،
    # والسجل يعود غير فعّال فلا يُحتسب مستردًا مرتين.
    for recovery in billing.advance_recoveries.filter(status=ContractAdvanceRecovery.Status.POSTED):
        # قفل صف الدفعة: عكس متزامن مع استرداد جديد لا يقرأ متبقيًا قديمًا.
        ContractAdvance.objects.select_for_update().filter(pk=recovery.advance_id).first()
        recovery.status = ContractAdvanceRecovery.Status.REVERSED
        recovery.save(update_fields=("status",))
    billing.status = ProgressBilling.Status.REVERSED
    billing.save(update_fields=("status",))
    return billing


@transaction.atomic
@audited(
    action="create",
    resource_type="billing_collection",
    document=ProgressBilling,
    source="billing",
    fields=BILLING_AUDIT_FIELDS,
    log_document="result",
    result_fields=COLLECTION_AUDIT_FIELDS,
    label_field="number",
    details=billing_was_collected,
)
def collect_billing(
    *, company, branch, billing, treasury_account, collection_date, amount, notes="", user=None, branch_scope=None
) -> BillingCollection:
    """تحصيل من مستخلص عبر الخزينة — مرفوض عند تجاوز المستحق."""
    amount = _money(amount)
    # RISK-012: قفل صف المستخلص وإعادة قراءته — تحصيلان متزامنان
    # يتسلسلان، والثاني يرى المستحق بعد الأول فيُرفض الزائد.
    billing = ProgressBilling.objects.select_for_update(of=("self",)).select_related("project").get(pk=billing.pk)
    # فرع التحصيل: يتبع الشركة، ويتسق مع فرع المشروع وفرع الخزينة —
    # بلا هذا كان تحصيل بفرع شركة أخرى أو فرع مختلف عن المشروع يمرّ
    # فيظهر التحصيل في فرع وقيده/مستخلصه في فرع آخر.
    if billing.company_id != company.pk:
        raise ValueError("المستخلص لا يتبع هذه الشركة.")
    _require_company(company, billing.project, "مشروع المستخلص")
    if branch is None:
        branch = billing.project.branch
    if branch is None:
        raise ValueError("فرع التحصيل مطلوب — حدّد فرعًا للتحصيل أو للمشروع.")
    if branch.company_id != company.pk:
        raise ValueError("فرع التحصيل لا يتبع هذه الشركة.")
    if billing.project.branch_id is not None and branch.pk != billing.project.branch_id:
        raise ValueError("فرع التحصيل لا يطابق فرع المشروع — حصّل من فرع المشروع.")
    # branch_scope: فرع المستخدم المحدود بفرع — تحصيل على فرع آخر خارج
    # نطاقه يُرفض ولو أرسل رقم الفرع في الطلب.
    _require_branch_scope(branch, branch_scope, "تحصيل المستخلص")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if treasury_account.branch_id is not None and treasury_account.branch_id != branch.pk:
        raise ValueError("فرع التحصيل لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    if billing.status not in (
        ProgressBilling.Status.APPROVED,
        ProgressBilling.Status.PAID,
    ):
        raise ValueError("لا يمكن التحصيل من مستخلص غير معتمَد.")
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # تحصيل بتاريخ مستقبلي يُرحَّل بقيد مؤرخ مستقبلًا فتتغير نقدية وذمة
    # فترة لم تحدث (بند ٣/٧).
    collection_date = assert_not_future(collection_date, label="تاريخ تحصيل المستخلص")
    # التحصيل حق أنشأه المستخلص: تاريخه لا يسبق تاريخ المستخلص، وإلا ظهرت
    # نقدية تحصيل في فترة قبل وجود المستند الذي أنشأ الحق (بند ٤١).
    if billing.billing_date and collection_date < billing.billing_date:
        raise ValueError(
            f"تاريخ التحصيل ({collection_date}) يسبق تاريخ المستخلص ({billing.billing_date}) — "
            "لا يُحصَّل مستخلص قبل تاريخه."
        )
    outstanding = billing_outstanding(billing)
    if amount > outstanding:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المستحق على المستخلص ({outstanding}).")
    assert_posting_date_order(
        company,
        BillingCollection,
        "collection_date",
        collection_date,
        posted_q=Q(status=BillingCollection.Status.POSTED),
        label="تحصيل مستخلص",
    )
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=collection_date,
        description=f"تحصيل مستخلص {document_label(billing)}",
        counterpart_account=customer_control_account(company),
        created_by=user,
        branch=branch,
    )
    collection = BillingCollection.objects.create(
        company=company,
        branch=branch,
        billing=billing,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        number=_next_number(company, "billing_collection_counter", "BCOLL"),
        collection_date=collection_date,
        amount=amount,
        notes=notes,
        created_by=user,
    )
    if billing_outstanding(billing) <= 0:
        billing.status = ProgressBilling.Status.PAID
        billing.save(update_fields=("status",))
    return collection


@transaction.atomic
@audited(
    action="reverse",
    resource_type="billing_collection",
    document=BillingCollection,
    source="collection_id",
    fields=COLLECTION_AUDIT_FIELDS,
    label_field="number",
    details=billing_collection_reversed,
)
def reverse_collection(collection_id, *, company, actor=None, branch_scope=None) -> BillingCollection:
    """عكس تحصيل مستخلص: حركة خزينة عكسية (صرف) — مرفوضة عند عدم كفاية
    رصيد الخزينة."""
    collection = (
        BillingCollection.objects.select_for_update()
        .select_related(
            "company",
            "billing",
            "treasury_account",
        )
        .get(pk=collection_id, company=company)
    )
    _assert_collection_documents(collection, company)
    _require_branch_scope(collection.branch, branch_scope, "تحصيل المستخلص")
    if collection.status != BillingCollection.Status.POSTED:
        raise ValueError("لا يوجد تحصيل مرحّل لعكسه.")
    txn = collection.treasury_transaction
    if txn is None or txn.journal_entry.status != "POSTED":
        raise ValueError("التحصيل مرتبط بقيد غير مرحّل؛ راجع المستندات.")
    counter = post_treasury_transaction(
        company=collection.company,
        treasury_account=collection.treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=collection.amount,
        transaction_date=clock_today(),
        description=f"عكس تحصيل مستخلص {document_label(collection.billing)}",
        counterpart_account=customer_control_account(collection.company),
        created_by=actor,
        branch=collection.branch,
    )
    collection.reversal_transaction = counter
    collection.status = BillingCollection.Status.REVERSED
    collection.save(update_fields=("reversal_transaction", "status"))
    billing = collection.billing
    if billing.status == ProgressBilling.Status.PAID and billing_outstanding(billing) > 0:
        billing.status = ProgressBilling.Status.APPROVED
        billing.save(update_fields=("status",))
    return collection


@transaction.atomic
@audited(
    action="create",
    resource_type="retention_release",
    document=ProgressBilling,
    source="billing_id",
    fields=BILLING_AUDIT_FIELDS,
    log_document="result",
    result_fields=RETENTION_RELEASE_AUDIT_FIELDS,
    label=retention_release_label,
    details=retention_release_created,
)
def release_retention(
    billing_id, amount, *, company, release_date=None, actor=None, branch_scope=None
) -> RetentionRelease:
    """إفراج عن محجوز ضمان مستخلص عند التسليم: مدين 1100 / دائن 1310."""
    amount = _money(amount)
    billing = (
        ProgressBilling.objects.select_for_update()
        .select_related(
            "company",
            "project",
        )
        .get(pk=billing_id, company=company)
    )
    _assert_billing_documents(billing, company)
    _require_branch_scope(billing.project.branch, branch_scope, "الإفراج عن المحجوز")
    if billing.status not in (
        ProgressBilling.Status.APPROVED,
        ProgressBilling.Status.PAID,
    ):
        raise ValueError("لا يمكن الإفراج عن محجوز مستخلص غير معتمَد.")
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    release_date = assert_not_future(release_date, label="تاريخ الإفراج عن المحجوز")
    # مقاولات ١٣: لا إفراج قبل استحقاق المحجوز في العقد إن حُدد.
    due = getattr(billing.contract, "retention_due_date", None) if billing.contract_id else None
    if due is not None and (release_date or clock_today()) < due:
        raise ValueError(f"محجوز الضمان لا يستحق الإفراج قبل {due} — الإفراج المبكر يلغي ضمان التسليم.")
    remaining = retention_remaining(billing)
    if amount > remaining:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المحجوز المتبقي ({remaining}).")
    accounts = _accounts(billing.company)
    entry = post_journal(
        company=billing.company,
        entry_date=release_date or clock_today(),
        description=f"إفراج عن محجوز ضمان مستخلص {document_label(billing)}",
        lines=[
            {"account": accounts["receivable"], "debit": amount, "credit": Decimal("0")},
            {"account": accounts["retention_receivable"], "debit": Decimal("0"), "credit": amount},
        ],
        source_type="retention_release",
        source_id=billing.pk,
        created_by=actor,
        branch=billing.project.branch,
    )
    release = RetentionRelease.objects.create(
        company=billing.company,
        billing=billing,
        release_date=release_date or clock_today(),
        amount=amount,
        journal_entry=entry,
        created_by=actor,
    )
    if billing.status == ProgressBilling.Status.PAID and billing_outstanding(billing) > 0:
        billing.status = ProgressBilling.Status.APPROVED
        billing.save(update_fields=("status",))
    return release


@transaction.atomic
@audited(
    action="reverse",
    resource_type="retention_release",
    document=RetentionRelease,
    source="release_id",
    fields=RETENTION_RELEASE_AUDIT_FIELDS,
    label=retention_release_doc_label,
    details=retention_release_reversed,
)
def reverse_retention_release(release_id, *, company, actor=None, branch_scope=None) -> RetentionRelease:
    """عكس إفراج محجوز — مرفوض إن كان المبلغ المُفرَج عنه قد حُصِّل بالفعل."""
    release = (
        RetentionRelease.objects.select_for_update()
        .select_related(
            "company",
            "billing",
            "billing__project",
        )
        .get(pk=release_id, company=company)
    )
    _assert_retention_release_documents(release, company)
    _require_branch_scope(release.billing.project.branch, branch_scope, "الإفراج عن المحجوز")
    if release.status != RetentionRelease.Status.POSTED:
        raise ValueError("لا يوجد إفراج مرحّل لعكسه.")
    billing = release.billing
    # القابل للتحصيل بعد العكس = الصافي + المحجوز المُفرَج عنه بعد استبعاد
    # هذا الإفراج نفسه (retention_released لا يزال يعدّه قبل تغيير حالته).
    new_collectible = _money(billing.net_amount + retention_released(billing) - release.amount)
    if billing_collected(billing) > new_collectible:
        raise ValueError("المبلغ المُفرَج عنه حُصِّل بالفعل — اعكس التحصيل أولًا.")
    if release.journal_entry is None:
        raise ValueError("الإفراج بلا قيد مرحّل.")
    reverse_journal(release.journal_entry, created_by=actor)
    release.status = RetentionRelease.Status.REVERSED
    release.save(update_fields=("status",))
    # إفراج كان قد أعاد المستخلص من PAID إلى APPROVED (زاد القابل للتحصيل)
    # يعود إلى PAID عند عكسه إذا كان المحصَّل يغطي الصافي وحده (L-009).
    if billing.status == ProgressBilling.Status.APPROVED and billing_outstanding(billing) <= 0:
        billing.status = ProgressBilling.Status.PAID
        billing.save(update_fields=("status",))
    return release


# ---------------------------------------------------------------------------
# صرف مواد ومصروفات مباشرة
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="post",
    resource_type="material_issue",
    document=MaterialIssue,
    source="issue_id",
    fields=MATERIAL_ISSUE_AUDIT_FIELDS,
    label_field="number",
    details=material_issue_posted,
)
def post_material_issue(issue_id, *, company, actor=None, branch_scope=None) -> MaterialIssue:
    """ترحيل صرفية مواد: صرف من المخزون بتكلفة محرك الجرد + قيد
    مدين 6300 / دائن حساب مخزون الصنف."""
    issue = (
        MaterialIssue.objects.select_for_update()
        .select_related(
            "company",
            "branch",
            "project",
            "product",
        )
        .get(pk=issue_id, company=company)
    )
    _assert_material_issue_documents(issue, company)
    _require_branch_scope(issue.branch, branch_scope, "صرفية المواد")
    # إعادة فحص فرع المشروع عند الترحيل: مسودة محفوظة عبر ثغرة قديمة
    # (فرع لا يطابق فرع المشروع) تبقى قابلة للترحيل ما لم يُفحص هنا.
    _require_project_branch(issue.branch, issue.project, "فرع الصرفية")
    if issue.status != MaterialIssue.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل صرفية ليست مسودة.")
    if issue.quantity <= 0:
        raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
    # تكلفة الصرفية لا تُعرف إلا بعد الاستهلاك؛ يُقدَّر الحارس بسعر الشراء
    # الحالي × الكمية (تقدير صريح في رسالة التجاوز).
    estimated_cost = _money(issue.quantity * (issue.product.purchase_price or Decimal("0")))
    assert_project_budget_allows(company, issue.project, estimated_cost, actor=actor, label="صرفية مواد")
    # صرفية بتاريخ مستقبل تُخرج مخزونًا وتحمّل تكلفة قبل حدوثها (M-021).
    issue.issue_date = assert_not_future(issue.issue_date, label="تاريخ صرفية المواد", today=clock_today())
    assert_posting_date_order(
        issue.company,
        MaterialIssue,
        "issue_date",
        issue.issue_date,
        posted_q=Q(status=MaterialIssue.Status.POSTED),
        label="صرفية مواد",
        exclude_pk=issue.pk,
    )
    _assign_number_shared(issue, "material_issue_counter", "MI")
    # مخزن الصرف: المحدد على الصرفية، وإلا المخزن الافتراضي لمحرك التكلفة.
    # مخزن محدد يُتحقق منه ويُرفض الترحيل لو لم يكفِ رصيده — بلا سحب
    # صامت من مخزن آخر.
    issue_warehouse = issue.warehouse
    if issue_warehouse is not None:
        if issue_warehouse.company_id != issue.company_id or issue_warehouse.branch_id != issue.branch_id:
            raise ValueError("مخزن الصرف لا يتبع فرع الصرفية وشركتها.")
        if not issue_warehouse.is_active:
            raise ValueError(f"المخزن {issue_warehouse.code} غير نشط.")
        available = Stock.objects.filter(
            company=issue.company, branch=issue.branch, product=issue.product, warehouse=issue_warehouse
        ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
        if available < issue.quantity:
            raise ValueError(
                f"رصيد المخزن {issue_warehouse.code} من {issue.product.name} غير كافٍ "
                f"(المتاح {available}، المطلوب {issue.quantity}) — اختر مخزنًا آخر أو رصّد الكمية."
            )
    # مادة متتبعة: الصرف يمرّ على تشغيلات الفرع غير المنتهية أو سيريالاته
    # المتاحة — لا صرف من تشغيلة منتهية ولا سيريال يبقى متاحًا بعد خروجه.
    # شرائح التشغيلات تُحفظ على الصرفية: المرتجع والعكس يردّان الكمية
    # للتشغيلة نفسها لا للمخزون العام وحده.
    tracking = issue.product.tracking_mode
    issued_batches = []
    issued_serials = []
    total_cost = Decimal("0")
    breakdown = []
    if tracking == Product.TrackingMode.BATCH:
        # ترتيب الحسم: شرائح التشغيلة **أولًا** (أقدم صلاحية، وبلا منتهية)،
        # ثم تُستهلك طبقة التكلفة **مقيَّدة بالتشغيلة نفسها**. كان العكس:
        # التكلفة تُستهلك بلا قيد تشغيلة (FIFO بتاريخ الاستلام، بلا استثناء
        # المنتهي) والتشغيلة تُحسم بعدها بترتيب آخر — فتخصم الصرفية تكلفة
        # طبقة تشغيلة منتهية أو تشغيلة أخرى غير المسجَّلة في batch_breakdown.
        slices = consume_batch_fifo(
            company=issue.company,
            branch=issue.branch,
            product=issue.product,
            quantity=issue.quantity,
            # صرف مواد لمشروع = صرف فعلي: لا يُصرف من تشغيلة منتهية.
            skip_expired=True,
            on_date=issue.issue_date,
            # تشغيلات مخزن الصرف وحده: رصيد التشغيلة على مستوى الفرع،
            # والطبقات على مستوى المخزن — بلا الفلتر تُحسم تشغيلة من
            # مخزن آخر ثم تُطلب طبقتها من مخزن الصرف فتُوقف الصرفية.
            warehouse=issue_warehouse,
        )
        for batch, taken in slices:
            # تشغيلة بلا أي طبقة تكلفة (بيانات قديمة: تشغيلة أُنشئت بلا
            # استلام مقيَّم): تُستهلك طبقات المخزن العامة مع تعليم الشريحة
            # batch_layers_missing، فلا يمرّ الخلط صامتًا ولا تتعطّل بيانات
            # قديمة سليمة. أما تشغيلة لها طبقات ولا تكفي فترفض.
            batch_has_layers = StockCostLayer.objects.filter(
                company=issue.company, branch=issue.branch, product=issue.product, batch=batch
            ).exists()
            slice_cost, slice_breakdown = consume_stock_detail(
                company=issue.company,
                branch=issue.branch,
                product=issue.product,
                quantity=taken,
                kind="PROJECT_ISSUE",
                source_type="material_issue",
                source_id=issue.pk,
                created_by=actor,
                # مخزن الصرف يقيّد استهلاك الطبقات أيضًا في مسار التشغيلة:
                # كان يُمرَّر في المسار العادي وحده، فصرفية صنف متتبع
                # بالتشغيلة تفحص رصيد المخزن المحدد ثم تسحب طبقة تكلفة من
                # مخزن آخر — فينقص مخزن ويزيد آخر والمستند يقول غير ذلك.
                warehouse=issue_warehouse,
                **({} if not batch_has_layers else {"batch": batch}),
            )
            total_cost += slice_cost
            for chunk in slice_breakdown:
                if not batch_has_layers:
                    chunk["batch_layers_missing"] = True
                breakdown.append(chunk)
            issued_batches.append(
                {
                    "batch_id": batch.pk,
                    "quantity": str(taken),
                    **({} if batch_has_layers else {"batch_layers_missing": True}),
                }
            )
        # فحص إلزامي: كل شريحة تكلفة يجب أن تخصّ تشغيلة من الشرائح المصروفة،
        # ومجموع كميات الطبقات = مجموع كميات التشغيلات. لا رجوع صامت لمتوسط
        # ولا لطبقة تشغيلة أخرى.
        sliced_batches = {batch.pk for batch, _ in slices}
        for chunk in breakdown:
            if chunk.get("batch_layers_missing"):
                continue
            if chunk.get("batch_id") not in sliced_batches:
                raise ValueError(
                    f"تكلفة صرفية {issue.product.name} جاءت من طبقة تشغيلة غير المصروفة "
                    f"({chunk.get('batch_id')}) — أُوقفت الصرفية."
                )
        if sum(Decimal(chunk["quantity"]) for chunk in breakdown) != issue.quantity:
            raise ValueError(f"طبقات تكلفة {issue.product.name} لا تساوي كميات التشغيلات المصروفة — أُوقفت الصرفية.")
    else:
        total_cost, breakdown = consume_stock_detail(
            company=issue.company,
            branch=issue.branch,
            product=issue.product,
            quantity=issue.quantity,
            kind="PROJECT_ISSUE",
            source_type="material_issue",
            source_id=issue.pk,
            created_by=actor,
            warehouse=issue_warehouse,
        )
        if tracking == Product.TrackingMode.SERIAL:
            issued_serials = consume_tracked_stock(
                company=issue.company,
                branch=issue.branch,
                product=issue.product,
                quantity=issue.quantity,
                warehouse=issue_warehouse,
            )
    accounts = _accounts(issue.company)
    inventory_account = ProductAccountResolver(issue.company).account(issue.product, "inventory_account")
    entry = post_journal(
        company=issue.company,
        entry_date=issue.issue_date,
        description=f"صرف مواد لمشروع {issue.project.name} — {issue.product.name}",
        lines=[
            {"account": accounts["project_cost"], "debit": total_cost, "credit": Decimal("0")},
            {"account": inventory_account, "debit": Decimal("0"), "credit": total_cost},
        ],
        source_type="material_issue",
        source_id=issue.pk,
        created_by=actor,
        branch=issue.branch,
    )
    unit_cost = _money(total_cost / issue.quantity if issue.quantity else Decimal("0"))
    issue.unit_cost = unit_cost
    issue.total_cost = total_cost
    issue.layer_breakdown = breakdown
    issue.batch_breakdown = issued_batches
    issue.journal_entry = entry
    issue.status = MaterialIssue.Status.POSTED
    issue.save(
        update_fields=(
            "number",
            "unit_cost",
            "total_cost",
            "layer_breakdown",
            "batch_breakdown",
            "journal_entry",
            "status",
        )
    )
    if issued_serials:
        log_action(
            user=actor,
            company=issue.company,
            action="material_issue_serials",
            resource_type="material_issue",
            object_id=issue.pk,
            label=f"صرف سيريالات — صرفية {issue.number}",
            details={"serials": issued_serials, "product": issue.product.name},
        )
    return issue


def _reversal_date(value, *, not_before=None, label="تاريخ العكس"):
    """تاريخ تنفيذ العكس: اليوم افتراضيًا، لا تاريخ المستند الأصلي (L-003).

    العكس يقع في فترته ولا يسبق المستند. تأريخه بتاريخ المستند كان يجعل
    الفترة الأصلية صافية صفرًا كأن الحركة لم تقع، ويحبسه بعد إقفالها لأن
    ``reverse_journal`` يرفض الترحيل في فترة مقفلة.
    """
    if value in (None, ""):
        resolved = clock_today()
        return resolved if not_before is None or resolved >= not_before else not_before
    if isinstance(value, datetime.date):
        resolved = value
    else:
        try:
            resolved = datetime.date.fromisoformat(str(value).strip()[:10])
        except ValueError as exc:
            raise ValueError(f"{label} غير صحيح.") from exc
    if not_before is not None and resolved < not_before:
        raise ValueError(f"{label} ({resolved}) يسبق تاريخ المستند ({not_before}).")
    return resolved


@transaction.atomic
@audited(
    action="reverse",
    resource_type="material_issue",
    document=MaterialIssue,
    source="issue_id",
    fields=MATERIAL_ISSUE_AUDIT_FIELDS,
    label_field="number",
    details=material_issue_reversed,
)
def reverse_material_issue(issue_id, *, company, actor=None, branch_scope=None, entry_date=None) -> MaterialIssue:
    """عكس صرفية مواد: إعادة شرائح الطبقات المستهلَكة بعينها
    (لا متوسط مخلوط يغيّر FIFO اللاحق) + عكس القيد. صرفية قديمة
    بلا تفصيل محفوظ تعود بالمتوسط كما كان."""
    issue = (
        MaterialIssue.objects.select_for_update()
        .select_related(
            "company",
            "branch",
            "project",
            "product",
        )
        .get(pk=issue_id, company=company)
    )
    _assert_material_issue_documents(issue, company)
    _require_branch_scope(issue.branch, branch_scope, "صرفية المواد")
    if issue.status != MaterialIssue.Status.POSTED:
        raise ValueError("لا يوجد صرفية مرحّلة لعكسها.")
    if issue.returned_quantity and issue.returned_quantity > 0:
        # المرتجع المرحّل رد جزءًا من الكمية للمخزون أصلًا، فعكس الصرفية
        # كاملة يرد ذلك الجزء مرة ثانية ويرفع الرصيد فوق الحقيقة.
        raise ValueError(
            "الصرفية عليها مرتجع مرحّل — اعكس المرتجع أولًا ثم اعكس الصرفية، وإلا رجعت الكمية مرتين للمخزون."
        )
    if issue.journal_entry is None:
        raise ValueError("الصرفية بلا قيد مرحّل.")
    # تاريخ عكس واحد للمستند كله: قيد العكس وقيود فرق التكلفة بنفس اليوم.
    # تأريخ فروق التكلفة بتاريخ الصرفية كان يفصل أثر العكس بين شهرين.
    reversal_date = _reversal_date(entry_date, not_before=issue.issue_date, label="تاريخ عكس الصرفية")
    # قيود فرق التكلفة (5100) التي أنشأتها الصرفية تُعكس معها. المفتاح هو
    # مفتاح الترحيل نفسه: post_material_issue يكتبها بـsource_id=issue.pk
    # (لا رقم المستند)، فالبحث برقم المستند كان لا يطابق أي قيد أبدًا.
    from retail.costing import reverse_cost_variance_journals

    reverse_cost_variance_journals(
        company=issue.company,
        source_type="material_issue",
        source_id=issue.pk,
        created_by=actor,
        entry_date=reversal_date,
    )
    # مفتاح العكس مختلف عن مفتاح الصرف الأصلي (material_issue): الترحيل
    # في post_material_issue يكتب حركة الصرف بنفس المصدر والنوع، فحارس
    # بمفتاح الصرف الأصلي كان يجد حركة الصرف نفسها ويرفض العكس دائمًا.
    # نفس نمط عكس فاتورة المبيعات (sales_invoice_reverse).
    assert_stock_not_restored(
        company=issue.company,
        source_type="material_issue_reverse",
        source_id=issue.pk,
        kind="PROJECT_ISSUE",
    )
    if issue.layer_breakdown:
        restore_stock_layers(
            company=issue.company,
            branch=issue.branch,
            product=issue.product,
            breakdown=issue.layer_breakdown,
            kind="PROJECT_ISSUE",
            source_type="material_issue_reverse",
            source_id=issue.pk,
            created_by=actor,
            # يوم العكس المقرَّر للمستند كله — لا تاريخ اليوم ولا تاريخ الصرفية.
            movement_date=reversal_date,
        )
    else:
        restore_stock(
            company=issue.company,
            branch=issue.branch,
            product=issue.product,
            quantity=issue.quantity,
            unit_cost=issue.unit_cost,
            kind="PROJECT_ISSUE",
            source_type="material_issue_reverse",
            source_id=issue.pk,
            created_by=actor,
            movement_date=reversal_date,
        )
    # التشغيلات التي خرجت عند الصرف تعود برصيدها: المخزون العام كان
    # يرجع وحده فتبقى التشغيلات ناقصة ويختلف الرصيدان.
    if issue.product.tracking_mode == Product.TrackingMode.BATCH:
        _apply_batch_delta(
            chunks=_document_batch_breakdown(issue),
            company=issue.company,
            branch=issue.branch,
            product=issue.product,
            sign=1,
            label="عكس الصرفية",
        )
    reverse_journal(issue.journal_entry, created_by=actor, entry_date=reversal_date)
    issue.status = MaterialIssue.Status.REVERSED
    issue.save(update_fields=("status",))
    return issue


# ---------------------------------------------------------------------------
# مرتجع جزئي من صرفية مواد
# ---------------------------------------------------------------------------

MATERIAL_ISSUE_RETURN_AUDIT_FIELDS = (
    "number",
    "quantity",
    "total_cost",
    "warehouse",
    "return_date",
    "status",
)

_STEP = Decimal("0.001")


def material_return_breakdown(issue, quantity):
    """توزيع الكمية المرتجعة على شرائح طبقات الصرفية بأكبر البواقي.

    exact_i = qty_i × R / Q، ثم floor لثلاث خانات، والباقي (بمقدار 0.001)
    يُوزَّع وحدةً وحدة على أكبر الكسور، وعند التساوي تُقدَّم الشريحة الأسبق —
    فالمجموع يساوي الكمية المرتجعة بالضبط والنتيجة حتمية. صرفية قديمة بلا
    تفصيل طبقات تُعاد كشريحة واحدة بتكلفة الوحدة المحفوظة.
    """
    quantity = Decimal(quantity)
    chunks = [dict(chunk) for chunk in (issue.layer_breakdown or [])]
    if not chunks:
        if quantity <= 0:
            return []
        return [
            {
                "layer_id": None,
                "quantity": str(quantity),
                "unit_cost": str(issue.unit_cost),
                "warehouse_id": None,
            }
        ]
    # المتبقي من كل شريحة: تفصيل الصرفية ناقص ما أرجعته المرتجعات المرحّلة
    # قبل هذا المستند. بلا ذلك يُحسب نصيب الشريحة من التفصيل الكامل كل مرة،
    # فتتجاوز المرتجعات المتكررة كمية الشريحة.
    returned_by_layer = {}
    previous = ()
    if getattr(issue, "pk", None) is not None:
        previous = MaterialIssueReturn.objects.filter(
            material_issue=issue, status=MaterialIssueReturn.Status.POSTED
        ).values_list("layer_breakdown", flat=True)
    for breakdown in previous:
        for chunk in breakdown or []:
            layer_id = chunk.get("layer_id")
            returned_by_layer[layer_id] = returned_by_layer.get(layer_id, Decimal("0")) + Decimal(
                str(chunk["quantity"])
            )
    for chunk in chunks:
        layer_id = chunk.get("layer_id")
        remaining = Decimal(str(chunk["quantity"])) - returned_by_layer.get(layer_id, Decimal("0"))
        chunk["quantity"] = str(max(remaining, Decimal("0")))
    chunks = [chunk for chunk in chunks if Decimal(str(chunk["quantity"])) > 0]

    if not chunks:
        raise ValueError("لا يوجد متبقٍ من شرائح هذه الصرفية للإرجاع.")
    # المقام هو المتبقي الكلي في الشرائح لا كمية الصرفية الأصلية: بعد إرجاعات
    # سابقة صار المتاح أقل، والنسبة تُحسب على المتاح.
    total = sum((Decimal(str(chunk["quantity"])) for chunk in chunks), Decimal("0"))
    if total <= 0:
        raise ValueError("لا يوجد متبقٍ من شرائح هذه الصرفية للإرجاع.")
    exact = []
    bases = []
    for index, chunk in enumerate(chunks):
        chunk_qty = Decimal(str(chunk["quantity"]))
        value = chunk_qty * quantity / total
        base = value.quantize(_STEP, rounding=ROUND_DOWN)
        exact.append((value - base, index))
        bases.append(base)
    leftover = quantity - sum(bases)
    for _, index in sorted(exact, key=lambda pair: (-pair[0], pair[1])):
        if leftover < _STEP:
            break
        bases[index] += _STEP
        leftover -= _STEP
    result = []
    for chunk, base in zip(chunks, bases):
        if base <= 0:
            continue
        result.append(
            {
                "layer_id": chunk.get("layer_id"),
                "quantity": str(base),
                "unit_cost": str(chunk.get("unit_cost") or issue.unit_cost),
                "warehouse_id": chunk.get("warehouse_id"),
            }
        )
    if leftover >= _STEP:
        raise ValueError("تعذّر توزيع الكمية المرتجعة على طبقات الصرفية.")
    return result


def material_return_cost(breakdown):
    """قيمة المرتجع من شرائحه لا من متوسط مخلوط."""
    total = Decimal("0")
    for chunk in breakdown:
        total += Decimal(str(chunk["quantity"])) * Decimal(str(chunk["unit_cost"]))
    return _money(total)


def _assert_returnable(issue, quantity, warehouse):
    if issue.status == MaterialIssue.Status.REVERSED:
        raise ValueError("لا يمكن الإرجاع من صرفية معكوسة — العكس ردّ المواد كلها للمخزن أصلًا.")
    if issue.status != MaterialIssue.Status.POSTED:
        raise ValueError("لا يمكن الإرجاع من صرفية غير مرحّلة.")
    if quantity <= 0:
        raise ValueError("الكمية المرتجعة يجب أن تكون أكبر من صفر.")
    remaining = issue.quantity - issue.returned_quantity
    if quantity > remaining:
        raise ValueError(
            f"الكمية المرتجعة {quantity} أكبر من المتبقي {remaining} "
            f"(المصروف {issue.quantity}، المرتجع سابقًا {issue.returned_quantity})."
        )
    if warehouse is None:
        raise ValueError("المخزن المستلم إلزامي.")
    if warehouse.company_id != issue.company_id or warehouse.branch_id != issue.branch_id:
        raise ValueError("المخزن المستلم من فرع آخر.")


def _assert_return_date(issue, return_date):
    """تاريخ المرتجع لا يسبق تاريخ الصرفية — إرجاع قبل الصرف لا وجود له.

    المرتجع يعكس تكلفة مصروفة فعلًا في تاريخ الصرف؛ تاريخ سابق عليها
    يُخرج مخزونًا وقيدًا في فترة قبل الحدث اللي أنشأه، فيتغيّر رقم
    فترة مقفلة أو إقرار مقدَّم بأثر رجعي.
    """
    if return_date is None:
        raise ValueError("تاريخ المرتجع إلزامي.")
    if return_date < issue.issue_date:
        raise ValueError(
            f"تاريخ المرتجع {return_date} قبل تاريخ الصرفية {issue.issue_date} — لا يمكن إرجاع مواد قبل صرفها."
        )


@audited(
    action="create",
    resource_type="material_issue_return",
    document=MaterialIssueReturn,
    source=None,
    log_document="result",
    fields=MATERIAL_ISSUE_RETURN_AUDIT_FIELDS,
    label_field="number",
)
def create_material_issue_return(
    *,
    company,
    material_issue,
    quantity,
    warehouse,
    return_date,
    notes="",
    user=None,
    branch_scope=None,
):
    """إنشاء مسودة مرتجع — تحقق مبدئي فقط، والقرار النهائي عند الترحيل."""
    quantity = Decimal(quantity)
    _require_branch_scope(material_issue.branch, branch_scope, "مرتجع صرفية المواد")
    _assert_returnable(material_issue, quantity, warehouse)
    _assert_return_date(material_issue, return_date)
    return MaterialIssueReturn.objects.create(
        company=company,
        branch=material_issue.branch,
        material_issue=material_issue,
        product=material_issue.product,
        quantity=quantity,
        warehouse=warehouse,
        return_date=return_date,
        notes=notes,
        created_by=user,
    )


@transaction.atomic
@audited(
    action="post",
    resource_type="material_issue_return",
    document=MaterialIssueReturn,
    source="return_id",
    fields=MATERIAL_ISSUE_RETURN_AUDIT_FIELDS,
    label_field="number",
)
def post_material_issue_return(return_id, *, company, actor=None, branch_scope=None) -> MaterialIssueReturn:
    """ترحيل مرتجع: إعادة الشرائح للمخزن + قيد مدين حساب مخزون الصنف / دائن 6300."""
    document = (
        MaterialIssueReturn.objects.select_for_update()
        .select_related("company", "branch", "material_issue", "product", "warehouse")
        .get(pk=return_id, company=company)
    )
    if document.status != MaterialIssueReturn.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل مرتجع ليس مسودة.")
    issue = (
        MaterialIssue.objects.select_for_update()
        .select_related("company", "branch", "project", "product")
        .get(pk=document.material_issue_id)
    )
    _require_branch_scope(issue.branch, branch_scope, "مرتجع صرفية المواد")
    _assert_returnable(issue, document.quantity, document.warehouse)
    _assert_return_date(issue, document.return_date)
    # الفترة الضريبية للصرفية: قيد عكسي بتاريخ داخلها يغيّر أرقام إقرار مقدَّم.
    assert_period_not_filed(company, issue.issue_date)
    _check_period_open(company, issue.issue_date)
    _check_period_open(company, document.return_date)
    assert_stock_not_restored(
        company=company,
        source_type="material_issue_return",
        source_id=document.pk,
        kind="PROJECT_ISSUE",
    )
    breakdown = material_return_breakdown(issue, document.quantity)
    total_cost = material_return_cost(breakdown)
    # الشرائح كما استُعيدت فعلًا (لا كما حُسبت): العكس يخصم هذه الطبقات
    # نفسها بـconsume_stock_layers، فلا يسحب FIFO طبقة أخرى أرخص.
    restored = restore_stock_layers(
        company=company,
        branch=issue.branch,
        product=issue.product,
        breakdown=breakdown,
        kind="PROJECT_ISSUE",
        source_type="material_issue_return",
        source_id=document.pk,
        created_by=actor,
        # المخزن المستلم: الإرجاع لمخزن الصرف نفسه يفترض أن الصرف كان منه،
        # والصرفية لا تحمل مخزنًا.
        warehouse=document.warehouse,
        # تاريخ المرتجع لا تاريخ الترحيل.
        movement_date=document.return_date,
    )
    if restored:
        breakdown = restored
    # التشغيلات تعود برصيدها مع الكمية: المرتجع كان يرد المخزون العام
    # وحده فيبقى رصيد التشغيلات ناقصًا. الشرائح تُحفظ على المرتجع
    # ليعكسها عكسه بعينها.
    batch_chunks = []
    if issue.product.tracking_mode == Product.TrackingMode.BATCH:
        batch_chunks = _batch_slice(
            _document_batch_breakdown(issue),
            offset=issue.returned_quantity,
            quantity=document.quantity,
            product=issue.product,
        )
        _apply_batch_delta(
            chunks=batch_chunks,
            company=company,
            branch=issue.branch,
            product=issue.product,
            sign=1,
            label="مرتجع المواد",
        )
    accounts = _accounts(company)
    inventory_account = ProductAccountResolver(company).account(issue.product, "inventory_account")
    entry = post_journal(
        company=company,
        entry_date=document.return_date,
        description=f"مرتجع مواد من صرفية {issue.display_number} — {issue.product.name}",
        lines=[
            {"account": inventory_account, "debit": total_cost, "credit": Decimal("0")},
            {"account": accounts["project_cost"], "debit": Decimal("0"), "credit": total_cost},
        ],
        source_type="material_issue_return",
        source_id=document.pk,
        created_by=actor,
        branch=issue.branch,
    )
    _assign_number_shared(document, "material_issue_return_counter", "MIR")
    document.layer_breakdown = breakdown
    document.batch_breakdown = batch_chunks
    document.total_cost = total_cost
    document.journal_entry = entry
    document.status = MaterialIssueReturn.Status.POSTED
    document.save(
        update_fields=("number", "layer_breakdown", "batch_breakdown", "total_cost", "journal_entry", "status")
    )
    issue.returned_quantity = issue.returned_quantity + document.quantity
    issue.save(update_fields=("returned_quantity",))
    return document


@transaction.atomic
@audited(
    action="reverse",
    resource_type="material_issue_return",
    document=MaterialIssueReturn,
    source="return_id",
    fields=MATERIAL_ISSUE_RETURN_AUDIT_FIELDS,
    label_field="number",
)
def reverse_material_issue_return(return_id, *, company, actor=None, branch_scope=None) -> MaterialIssueReturn:
    """عكس مرتجع: إخراج الكمية المُعادة من المخزون وعكس القيد."""
    document = (
        MaterialIssueReturn.objects.select_for_update()
        .select_related("company", "branch", "material_issue", "product", "warehouse")
        .get(pk=return_id, company=company)
    )
    if document.status != MaterialIssueReturn.Status.POSTED:
        raise ValueError("لا يوجد مرتجع مرحّل لعكسه.")
    if document.journal_entry is None:
        raise ValueError("المرتجع بلا قيد مرحّل.")
    issue = MaterialIssue.objects.select_for_update().get(pk=document.material_issue_id)
    _require_branch_scope(issue.branch, branch_scope, "مرتجع صرفية المواد")
    # إخراج ما أُعيد بعينه: نفس شرائح المستند لا FIFO عام قد يسحب طبقة
    # أرخص موجودة في المخزن المستلم، فيختلف نقص المخزون عن عكس القيد.
    # وكل شريحة تخرج من مخزنها المحفوظ في layer_breakdown — المرتجع قد
    # يكون أُعيد إلى مخزن غير مخزن الصرف، ومخزن المستند ليس بالضرورة
    # مخزن الشريحة.
    from warehouses.models import Warehouse

    chunks = document.layer_breakdown or [
        {
            "layer_id": None,
            "quantity": str(document.quantity),
            "unit_cost": "0",
            "warehouse_id": document.warehouse_id,
        }
    ]
    for chunk in chunks:
        warehouse_id = chunk.get("warehouse_id")
        if "warehouse_id" not in chunk:
            warehouse_id = document.warehouse_id
        consume_stock_layers(
            company=company,
            branch=issue.branch,
            product=issue.product,
            breakdown=[chunk],
            kind="PROJECT_ISSUE",
            source_type="material_issue_return_reverse",
            source_id=document.pk,
            created_by=actor,
            warehouse=(
                Warehouse.objects.filter(pk=warehouse_id, company=company).first() if warehouse_id is not None else None
            ),
            # يوم عكس المرتجع لا تاريخ الترحيل.
            movement_date=clock_today(),
        )
    # نفس التشغيلات التي ردّها المرتجع تخرج من رصيدها عند عكسه.
    if issue.product.tracking_mode == Product.TrackingMode.BATCH:
        _apply_batch_delta(
            chunks=_document_batch_breakdown(document),
            company=company,
            branch=issue.branch,
            product=issue.product,
            sign=-1,
            label="عكس المرتجع",
        )
    reverse_journal(document.journal_entry, created_by=actor)
    document.status = MaterialIssueReturn.Status.REVERSED
    document.save(update_fields=("status",))
    issue.returned_quantity = issue.returned_quantity - document.quantity
    issue.save(update_fields=("returned_quantity",))
    return document


@transaction.atomic
@audited(
    action="create",
    resource_type="direct_expense",
    document=DirectExpense,
    fields=DIRECT_EXPENSE_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
    details=direct_expense_created,
)
def create_direct_expense(
    *,
    company,
    branch,
    project,
    treasury_account,
    description,
    amount,
    expense_date,
    notes="",
    user=None,
    branch_scope=None,
    cost_center=None,
) -> DirectExpense:
    """مصروف مباشر على مشروع: صرف خزينة مقابل تكاليف المشاريع (6300) —
    مرفوض عند عدم كفاية الرصيد.

    مركز التكلفة (بند ٨٧) اختياري، ويصبح مطلوبًا إذا كانت الشركة تعمل
    بمراكز نشطة: 6300 حساب مصروف تحليلي، فبدون مركز يخرج المصروف من
    تقرير المصروفات حسب المركز بلا أثر ظاهر.
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    _require_company(company, project, "مشروع المصروف")
    assert_project_open_for_posting(project, label="مصروف مباشر")
    _require_company(company, branch, "فرع المصروف")
    _require_company(company, treasury_account, "حساب خزينة المصروف")
    # خزينة المصروف من فرع المصروف، والمصروف من فرع مشروعه: خزينة فرع
    # آخر كانت تصرف من فرع وتقيّد التكلفة على مشروع فرع آخر.
    _require_treasury_branch(treasury_account, branch, "حساب خزينة المصروف")
    _require_project_branch(branch, project, "فرع المصروف")
    # branch_scope: فرع المستخدم المحدود بفرع — مصروف على فرع آخر خارج
    # نطاقه يُرفض ولو أرسل رقم الفرع في الطلب.
    _require_branch_scope(branch, branch_scope, "المصروف المباشر")
    assert_project_budget_allows(company, project, amount, actor=user, label="مصروف مباشر")
    # مصروف بتاريخ مستقبل يخصم من الخزينة قبل أن يُدفع فعلًا (M-021).
    expense_date = assert_not_future(expense_date, label="تاريخ المصروف المباشر", today=clock_today())
    assert_posting_date_order(
        company,
        DirectExpense,
        "expense_date",
        expense_date,
        posted_q=Q(status=DirectExpense.Status.POSTED),
        label="مصروف مباشر",
    )
    # مركز التكلفة يُحلّ ويُفحص قبل أي إنشاء بيانات: طلب مرفوض كان
    # يُنشئ حساب 6300 في الدليل كأثر جانبي (مراجعة #229، الملاحظة ٣).
    # والوراثة: مركز المشروع إن لم يختر المستخدم مركزًا.
    if cost_center is None:
        cost_center = getattr(project, "cost_center", None)
    assert_expense_cost_center(
        company,
        project_cost_account(company),
        cost_center,
        label="المصروف المباشر",
    )
    expense_account = project_cost_account(company)
    # مركز التكلفة يُحفظ على سطر المصروف نفسه في القيد (6300) — عليه
    # يقرأ التقرير التحليلي. يُمرَّر كسطر مقابل صريح لأن الحركة بسطر
    # مقابل واحد لا تحمل مركزًا.
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=expense_date,
        description=f"مصروف مباشر — مشروع {project.name}: {description}",
        counterpart_lines=[
            {
                "account": expense_account,
                "debit": amount,
                "credit": Decimal("0"),
                **({"cost_center": cost_center} if cost_center is not None else {}),
            }
        ],
        created_by=user,
        # فرع المصروف نفسه: حركة خزينة بلا فرع تُخرج المصروف من تقارير فرعه.
        branch=branch,
    )
    expense = DirectExpense.objects.create(
        company=company,
        branch=branch,
        project=project,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        number=_next_number(company, "direct_expense_counter", "DEXP"),
        description=description,
        amount=amount,
        expense_date=expense_date,
        notes=notes,
        cost_center=cost_center,
        created_by=user,
    )
    return expense


@transaction.atomic
@audited(
    action="reverse",
    resource_type="direct_expense",
    document=DirectExpense,
    source="expense_id",
    fields=DIRECT_EXPENSE_AUDIT_FIELDS,
    label_field="number",
    details=direct_expense_reversed,
)
def reverse_direct_expense(expense_id, *, company, actor=None, branch_scope=None) -> DirectExpense:
    """عكس مصروف مباشر: حركة خزينة عكسية (قبض) مقابل 6300."""
    expense = (
        DirectExpense.objects.select_for_update()
        .select_related(
            "company",
            "project",
            "branch",
            "treasury_account",
        )
        .get(pk=expense_id, company=company)
    )
    _assert_direct_expense_documents(expense, company)
    _require_branch_scope(expense.branch, branch_scope, "المصروف المباشر")
    if expense.status != DirectExpense.Status.POSTED:
        raise ValueError("لا يوجد مصروف مرحّل لعكسه.")
    txn = expense.treasury_transaction
    if txn is None or txn.journal_entry.status != "POSTED":
        raise ValueError("المصروف مرتبط بقيد غير مرحّل؛ راجع المستندات.")
    counter = post_treasury_transaction(
        company=expense.company,
        treasury_account=expense.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=expense.amount,
        # نفس قاعدة بقية العكوس (تحصيل الزيارة/التحصيل): تاريخ العكس لا
        # يسبق تاريخ المستند الأصلي، فمصروف مؤرَّخ لاحقًا لا يُعكس قبله (L-009).
        transaction_date=max(clock_today(), expense.expense_date),
        description=f"عكس مصروف مباشر {document_label(expense)}",
        counterpart_account=project_cost_account(expense.company),
        created_by=actor,
        branch=expense.branch,
    )
    expense.reversal_transaction = counter
    expense.status = DirectExpense.Status.REVERSED
    expense.save(update_fields=("reversal_transaction", "status"))
    return expense


# ---------------------------------------------------------------------------
# إتلاف وفاقد مواد (M-024)
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="post",
    resource_type="material_loss",
    document=MaterialLoss,
    source="loss_id",
    fields=("number", "branch", "project", "product", "quantity", "reason", "loss_date", "total_cost", "status"),
    label_field="number",
)
def post_material_loss(loss_id, *, company, actor=None, branch_scope=None) -> MaterialLoss:
    """ترحيل إتلاف/فاقد: خروج المخزون بتكلفة الطبقات + قيد الخسارة.

    مدين 6300 لو الفاقد على مشروع (تكلفة المشروع)، أو 5200 فروقات جرد
    المخزون لو مستودع عام / دائن حساب مخزون الصنف (١٢٠٠ افتراضيًا).
    """
    loss = (
        MaterialLoss.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "project", "product")
        .get(pk=loss_id, company=company)
    )
    _require_company(company, loss.branch, "فرع المستند")
    _require_company(company, loss.product, "صنف المستند")
    _require_branch_scope(loss.branch, branch_scope, "إتلاف/فاقد المواد")
    if loss.project_id is not None:
        _require_company(company, loss.project, "مشروع المستند")
        _require_project_branch(loss.branch, loss.project, "فرع الإتلاف")
    if loss.status != MaterialLoss.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل مستند إتلاف ليس مسودة.")
    if loss.quantity <= 0:
        raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
    loss.loss_date = assert_not_future(loss.loss_date, label="تاريخ الإتلاف/الفاقد", today=clock_today())
    assert_posting_date_order(
        company,
        MaterialLoss,
        "loss_date",
        loss.loss_date,
        posted_q=Q(status=MaterialLoss.Status.POSTED),
        label="إتلاف/فاقد مواد",
        exclude_pk=loss.pk,
    )
    _assign_number_shared(loss, "material_loss", "ML")
    total_cost, breakdown = consume_stock_detail(
        company=loss.company,
        branch=loss.branch,
        product=loss.product,
        quantity=loss.quantity,
        kind="ADJUSTMENT_LOSS",
        source_type="material_loss",
        source_id=loss.pk,
        created_by=actor,
    )
    total_cost = _money(total_cost)
    if total_cost <= 0:
        raise ValueError("تكلفة الكمية صفر — راجع أرصدة المخزون قبل الترحيل.")
    # CON-8: الإتلاف على مشروع يخضع لحارس الميزانية (M-020) مثل الصرفية
    # والمصروف المباشر. الترتيب بعد استهلاك الطبقات ضرورة: التكلفة لا
    # تُعرف قبلها. الرفض داخل @transaction.atomic يرجّع استهلاك المخزون.
    if loss.project_id is not None:
        assert_project_budget_allows(loss.company, loss.project, total_cost, actor=actor, label="إتلاف/فاقد مواد")
    loss_account = (
        project_cost_account(loss.company)
        if loss.project_id is not None
        else stock_count_variance_account_for_seeding(loss.company)
    )
    entry = post_journal(
        company=loss.company,
        entry_date=loss.loss_date,
        description=(
            f"{loss.get_reason_display()} مواد — {loss.product.name} × {loss.quantity}"
            + (f" — مشروع {loss.project.name}" if loss.project_id else "")
        ),
        lines=[
            {"account": loss_account, "debit": total_cost, "credit": Decimal("0")},
            {
                "account": ProductAccountResolver(loss.company).account(loss.product, "inventory_account"),
                "debit": Decimal("0"),
                "credit": total_cost,
            },
        ],
        source_type="material_loss",
        source_id=loss.pk,
        created_by=actor,
        branch=loss.branch,
    )
    loss.unit_cost = (total_cost / loss.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    loss.total_cost = total_cost
    loss.layer_breakdown = breakdown
    loss.journal_entry = entry
    loss.status = MaterialLoss.Status.POSTED
    loss.save(
        update_fields=("number", "unit_cost", "total_cost", "layer_breakdown", "journal_entry", "status", "loss_date")
    )
    return loss


@transaction.atomic
@audited(
    action="reverse",
    resource_type="material_loss",
    document=MaterialLoss,
    source="loss_id",
    fields=("number", "branch", "project", "product", "quantity", "reason", "loss_date", "total_cost", "status"),
    label_field="number",
)
def reverse_material_loss(loss_id, *, company, actor=None, branch_scope=None) -> MaterialLoss:
    """عكس إتلاف/فاقد: إعادة الكمية للمخزون بتكلفتها + قيد عكسي."""
    loss = (
        MaterialLoss.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "project", "product")
        .get(pk=loss_id, company=company)
    )
    _require_branch_scope(loss.branch, branch_scope, "إتلاف/فاقد المواد")
    if loss.status != MaterialLoss.Status.POSTED:
        raise ValueError("لا يوجد مستند إتلاف مرحّل لعكسه.")
    if loss.journal_entry is None:
        raise ValueError("المستند بلا قيد مرحّل.")
    assert_stock_not_restored(
        company=loss.company,
        source_type="material_loss_reverse",
        source_id=loss.pk,
        kind="ADJUSTMENT_LOSS",
    )
    if loss.layer_breakdown:
        restore_stock_layers(
            company=loss.company,
            branch=loss.branch,
            product=loss.product,
            breakdown=loss.layer_breakdown,
            kind="ADJUSTMENT_LOSS",
            source_type="material_loss_reverse",
            source_id=loss.pk,
            created_by=actor,
            movement_date=clock_today(),
        )
    else:
        restore_stock(
            company=loss.company,
            branch=loss.branch,
            product=loss.product,
            quantity=loss.quantity,
            unit_cost=loss.unit_cost,
            kind="ADJUSTMENT_LOSS",
            source_type="material_loss_reverse",
            source_id=loss.pk,
            created_by=actor,
            movement_date=clock_today(),
        )
    reverse_journal(loss.journal_entry, created_by=actor)
    loss.status = MaterialLoss.Status.REVERSED
    loss.save(update_fields=("status",))
    return loss


# ---------------------------------------------------------------------------
# تكاليف العمالة والمعدات (M-024/ب)
# ---------------------------------------------------------------------------


@transaction.atomic
@audited(
    action="post",
    resource_type="project_resource_cost",
    document=ProjectResourceCost,
    source="cost_id",
    fields=("number", "branch", "project", "kind", "description", "hours", "rate", "amount", "cost_date", "status"),
    label_field="number",
)
def post_project_resource_cost(cost_id, *, company, actor=None, branch_scope=None) -> ProjectResourceCost:
    """ترحيل تكلفة عمالة/معدات: مدين 6300 / دائن الخزينة.

    الساعات × السعر = الإجمالي، ويُحفظ على المستند قبل الصرف فلا يتغير
    المبلغ بعد الترحيل.
    """
    cost = (
        ProjectResourceCost.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "project", "treasury_account")
        .get(pk=cost_id, company=company)
    )
    _require_company(company, cost.project, "مشروع التكلفة")
    _require_company(company, cost.branch, "فرع التكلفة")
    _require_company(company, cost.treasury_account, "حساب خزينة التكلفة")
    _require_branch_scope(cost.branch, branch_scope, "تكلفة العمالة/المعدات")
    _require_project_branch(cost.branch, cost.project, "فرع التكلفة")
    _require_treasury_branch(cost.treasury_account, cost.branch, "حساب خزينة التكلفة")
    if cost.status != ProjectResourceCost.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تكلفة ليست مسودة.")
    if cost.hours is None or cost.hours <= 0:
        raise ValueError("الساعات يجب أن تكون أكبر من صفر.")
    if cost.rate is None or cost.rate < 0:
        raise ValueError("سعر الساعة لا يكون سالبًا.")
    amount = _money(cost.hours * cost.rate)
    if amount <= 0:
        raise ValueError("إجمالي التكلفة يجب أن يكون أكبر من صفر.")
    cost.cost_date = assert_not_future(cost.cost_date, label="تاريخ تكلفة العمالة/المعدات", today=clock_today())
    assert_posting_date_order(
        company,
        ProjectResourceCost,
        "cost_date",
        cost.cost_date,
        posted_q=Q(status=ProjectResourceCost.Status.POSTED),
        label="تكلفة عمالة/معدات",
        exclude_pk=cost.pk,
    )
    assert_project_budget_allows(company, cost.project, amount, actor=actor, label=cost.get_kind_display())
    _assign_number_shared(cost, "project_resource_cost", "PRC")
    expense_account = project_cost_account(company)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=cost.treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=cost.cost_date,
        description=f"{cost.get_kind_display()} — مشروع {cost.project.name}: {cost.description}",
        counterpart_lines=[
            {
                "account": expense_account,
                "debit": amount,
                "credit": Decimal("0"),
                **({"cost_center": cost.cost_center} if cost.cost_center_id else {}),
            }
        ],
        created_by=actor,
        branch=cost.branch,
    )
    cost.amount = amount
    cost.treasury_transaction = txn
    cost.status = ProjectResourceCost.Status.POSTED
    cost.save(update_fields=("number", "amount", "treasury_transaction", "status", "cost_date"))
    return cost


@transaction.atomic
@audited(
    action="reverse",
    resource_type="project_resource_cost",
    document=ProjectResourceCost,
    source="cost_id",
    fields=("number", "branch", "project", "kind", "description", "hours", "rate", "amount", "cost_date", "status"),
    label_field="number",
)
def reverse_project_resource_cost(cost_id, *, company, actor=None, branch_scope=None) -> ProjectResourceCost:
    """عكس تكلفة عمالة/معدات: حركة خزينة عكسية (قبض) مقابل 6300."""
    cost = (
        ProjectResourceCost.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "project", "treasury_account")
        .get(pk=cost_id, company=company)
    )
    _require_branch_scope(cost.branch, branch_scope, "تكلفة العمالة/المعدات")
    if cost.status != ProjectResourceCost.Status.POSTED:
        raise ValueError("لا توجد تكلفة مرحّلة لعكسها.")
    txn = cost.treasury_transaction
    if txn is None or txn.journal_entry.status != "POSTED":
        raise ValueError("التكلفة مرتبطة بقيد غير مرحّل؛ راجع المستندات.")
    counter = post_treasury_transaction(
        company=cost.company,
        treasury_account=cost.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=cost.amount,
        transaction_date=max(clock_today(), cost.cost_date),
        description=f"عكس {cost.get_kind_display()} {document_label(cost)}",
        counterpart_account=project_cost_account(cost.company),
        created_by=actor,
        branch=cost.branch,
    )
    cost.reversal_transaction = counter
    cost.status = ProjectResourceCost.Status.REVERSED
    cost.save(update_fields=("reversal_transaction", "status"))
    return cost


# ---------------------------------------------------------------------------
# تقرير تكلفة المشروع
# ---------------------------------------------------------------------------


def assert_billing_adjustment_account(account, *, kind=None):
    """حساب بند إضافة/خصم مستخلص داخل طبيعته (مقاولات ١٤، دفعة ٣).

    كان الحارس يمنع شجرة 2140 فقط، فإضافة على نقدية/حقوق ملكية
    تخلق أصلًا وهميًا وتُرحَّل. الآن كقائمة الطبي البيضاء: الإضافة
    إيراد (4xxx) فقط، والخصم إيراد/مصروف أو ذمة خصم منبع (1140)
    لأن خصم المنبع أصل مشروع لا تخفيض إيراد. 2140 ممنوع دائمًا
    حتى لا ينفصل دفتر المقدمات الفرعي عن حسابه الرقابي.
    """
    if account_in_tree(account, "2140"):
        raise ValueError("لا يُستخدم حساب دفعات العملاء المقدمة (2140) أو فروعه في بنود تعديل المستخلص.")
    if kind is None:
        return

    if kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION:
        if account.kind != ChartOfAccount.Kind.REVENUE:
            raise ValueError(
                f"حساب بند الإضافة ({account.code} — {account.name_ar}) من نوع "
                f"«{account.get_kind_display()}» — بند الإضافة يُقيَّد على حساب إيرادات (4xxx) فقط؛ "
                "النقدية وحقوق الملكية تخلق أصلًا وهميًا خارج قائمة الدخل."
            )
    elif kind == ContractingInvoiceAdjustmentItem.Kind.DEDUCTION:
        if account.kind not in (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE) and not account_in_tree(
            account, "1140"
        ):
            raise ValueError(
                f"حساب بند الخصم ({account.code} — {account.name_ar}) من نوع "
                f"«{account.get_kind_display()}» — بند الخصم يُقيَّد على إيراد (4xxx) أو مصروف (6xxx) "
                "أو ذمة خصم المنبع (1140) فقط."
            )


def billing_adjustments_totals(billings):
    """إضافات المستخلصات وخصوماتها وصافيها (موقّع) من لقطات البنود المطبقة.

    كل بند إضافة/خصم لقطة على المستخلص تحمل الحساب المقابل الذي اختاره
    المستخدم، فيُجمع المبلغ كما رُحّل فعلًا ولا يُفترض حساب ثابت.
    """
    additions = Decimal("0")
    deductions = Decimal("0")
    for kind, amount in ContractingInvoiceAdjustment.objects.filter(billing__in=billings).values_list("kind", "amount"):
        if kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION:
            additions += amount
        else:
            deductions += amount
    additions = _money(additions)
    deductions = _money(deductions)
    return additions, deductions, _money(additions - deductions)


def billing_adjustments_pnl_net(billings):
    """صافي بنود التعديل التي تمس قائمة الدخل وحدها (حسابات 4/5/6).

    بند على حساب ميزانية — خصم منبع على 1140 مثلًا — أصل/التزام لا
    تخفيض ربح: ربح 30,000 وخصم منبع 10,000 كان يعرض 20,000. الحكم
    بنوع الحساب لا كوده: إيراد/مصروف فقط يدخل الربح.
    """

    net = Decimal("0")
    rows = ContractingInvoiceAdjustment.objects.filter(billing__in=billings).values_list(
        "kind", "amount", "account__kind"
    )
    for kind, amount, account_kind in rows:
        if account_kind not in (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE):
            continue
        # إضافة: دائن الحساب المقابل (إيراد يزيد/مصروف ينقص) فالربح
        # يزيد بالمبلغ؛ خصم: مدينه فالربح ينقص — الإشارة بنوع البند.
        sign = Decimal("1") if kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION else Decimal("-1")
        net += sign * amount
    return _money(net)


def _live_at_date(
    queryset,
    live_statuses,
    date_field,
    date_to,
    reversed_status,
    reversal_date_path="journal_entry__reversals__entry_date",
):
    """مستندات سارية بتاريخ `date_to`: حالتها الحالية + ما عُكس **بعد** التاريخ.

    بند ١٨٣: فلترة المستندات بالحالة الحالية كانت تخفي مستندًا كان ساريًا في
    تاريخ التقرير ثم عُكس بعده، فيظهر تقرير فترة سابقة كأن العمل لم يُنفَّذ.
    تاريخ العكس هو تاريخ مستند العكس المرحّل، لا تاريخ المستند الأصلي.
    `reversal_date_path` يحدّد من أين يُقرأ ذلك التاريخ: قيد اليومية
    (`journal_entry__reversals__entry_date`) أو حركة الخزينة
    (`reversal_transaction__transaction_date`) حسب المستند.
    بلا `date_to` تبقى الحالة الحالية وحدها (السلوك القديم).
    """
    if date_to is None:
        return queryset.filter(status__in=live_statuses)
    live = queryset.filter(status__in=live_statuses, **{f"{date_field}__lte": date_to})
    reversed_later = queryset.filter(
        status=reversed_status,
        **{f"{date_field}__lte": date_to},
        **{f"{reversal_date_path}__gt": date_to},
    )
    return (live | reversed_later).distinct()


def project_cost_report(project, *, date_to=None) -> dict:
    """تقرير تكلفة مشروع + قائمة دخل المشروع (إيراد المستخلصات مقابل التكاليف).

    الإيراد يبقى قيمة الأعمال المعتمدة (billing.amount) كما هي، والإضافات
    والخصومات تُعرض سطرًا مستقلًا بجانبه ولا تُدمج فيه؛ صافي الربح بعد
    هذا السطر يطابق أثر قيد المستخلص المرحّل.

    بند ٧٩ — `date_to` تاريخ قطع: بتمريره تُقرأ كل مستندات التقرير بتاريخ
    مستندها ≤ date_to (تاريخ المستخلص، صرفية المخزن، مرتجع المواد، المصروف
    المباشر، شهادة ودفعة مقاول الباطن، تكلفة المورد، إتلاف المواد، وقيمة
    العقد بتاريخ بدايته) بدل الحالة اللحظية التي تجمع كل مرحّل مهما كان
    تاريخه. بلا `date_to` النتيجة تبقى كما هي حرفيًا.

    ومع التقرير تقدير التكلفة عند الإتمام (EAC): المنفَق حتى تاريخ التقرير
    + الالتزام المتبقي على عقود مقاولي الباطن السارية (قيمة العقد ناقص
    المعتمد والمدفوع بلا شهادة، بحد أدنى صفر لكل عقد). الأساس التزامات
    موقّعة، لا نِسَب إنجاز ولا تنبؤ بسعر.
    """

    def _cut(queryset, field):
        # بلا date_to: نفس الاستعلام الحالي حرفيًا — لا شرط تاريخ إضافي.
        return queryset.filter(**{f"{field}__lte": date_to}) if date_to is not None else queryset

    billings = list(
        _live_at_date(
            ProgressBilling.objects.filter(project=project),
            (ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
            "billing_date",
            date_to,
            ProgressBilling.Status.REVERSED,
        )
    )
    revenue = sum((b.amount for b in billings), Decimal("0"))
    additions, deductions, adjustments_net = billing_adjustments_totals(billings)
    adjustments_pnl_net = billing_adjustments_pnl_net(billings)
    adjusted_revenue = _money(revenue + adjustments_net)
    retention_held = sum((b.retention_amount for b in billings), Decimal("0"))
    retention_rel = sum((retention_released(b) for b in billings), Decimal("0"))
    collectible = sum((billing_collectible(b) for b in billings), Decimal("0"))
    collected = sum((billing_collected(b) for b in billings), Decimal("0"))
    # صرفية عُكست **بعد** تاريخ التقرير كانت تكلفة قائمة فيه: فلتر الحالة
    # الحالية كان يخفيها فيقلّ التكلفة ويزيد ربح الفترة بأثر رجعي (نفس
    # قاعدة بند ١٨٣ المطبقة على المستخلصات والشهادات).
    materials = _cut(
        _live_at_date(
            MaterialIssue.objects.filter(project=project),
            (MaterialIssue.Status.POSTED,),
            "issue_date",
            date_to,
            MaterialIssue.Status.REVERSED,
        ),
        "issue_date",
    ).aggregate(total=Sum("total_cost"))["total"] or Decimal("0")
    # مرتجع المواد يعيد شرائح للمخزن بقيد مدين 1200 / دائن 6300، فتكلفة
    # المشروع في الدفتر تنقص بقيمته.
    material_returns = _cut(
        MaterialIssueReturn.objects.filter(
            material_issue__project=project,
            status=MaterialIssueReturn.Status.POSTED,
        ).filter(effective_linked_journal_q("journal_entry")),
        "return_date",
    ).aggregate(total=Sum("total_cost"))["total"] or Decimal("0")
    materials = _money(materials - material_returns)
    # مصروف مباشر عُكس **بعد** تاريخ التقرير كان تكلفة قائمة فيه: فلتر
    # الحالة الحالية كان يستبعده من كل تاريخ فيقلّ ربح الفترة الماضية.
    direct = _cut(
        _live_at_date(
            DirectExpense.objects.filter(project=project),
            (DirectExpense.Status.POSTED,),
            "expense_date",
            date_to,
            DirectExpense.Status.REVERSED,
            "reversal_transaction__transaction_date",
        ),
        "expense_date",
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # أساس الاستحقاق: تكلفة مقاول الباطن = الأعمال المعتمَدة
    # (شهادات) + مدفوعات بلا شهادة (تُعترف بها عند الدفع). الدفعات
    # المرتبطة بشهادة جزء من الشهادة فلا تُحسب مرتين.
    certified = _live_at_date(
        SubcontractorCertificate.objects.filter(contract__project=project),
        (SubcontractorCertificate.Status.APPROVED,),
        "certificate_date",
        date_to,
        SubcontractorCertificate.Status.REVERSED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # دفعة مقاول باطن عُكست بعد تاريخ التقرير: نفس القاعدة — تُحسب بتاريخها.
    unlinked = _cut(
        _live_at_date(
            SubcontractorPayment.objects.filter(contract__project=project, certificate__isnull=True),
            (SubcontractorPayment.Status.POSTED,),
            "payment_date",
            date_to,
            SubcontractorPayment.Status.REVERSED,
            "reversal_transaction__transaction_date",
        ),
        "payment_date",
    ).aggregate(cash=Sum("amount"), held=Sum("retention_held"))
    subcontractor = _money(certified) + _money((unlinked["cash"] or Decimal("0")) + (unlinked["held"] or Decimal("0")))
    # M-024/ب: العمالة والمعدات المرحّلة صارت بنود تكلفة مهيكلة على المشروع.
    # تكلفة عمالة/معدات عُكست بعد تاريخ التقرير كانت قائمة فيه — تُحسب بتاريخها.
    resource_costs = _cut(
        _live_at_date(
            ProjectResourceCost.objects.filter(project=project),
            (ProjectResourceCost.Status.POSTED,),
            "cost_date",
            date_to,
            ProjectResourceCost.Status.REVERSED,
            "reversal_transaction__transaction_date",
        ),
        "cost_date",
    ).aggregate(
        labor=Sum("amount", filter=Q(kind=ProjectResourceCost.Kind.LABOR)),
        equipment=Sum("amount", filter=Q(kind=ProjectResourceCost.Kind.EQUIPMENT)),
    )
    labor_cost = _money(resource_costs["labor"] or Decimal("0"))
    equipment_cost = _money(resource_costs["equipment"] or Decimal("0"))
    # CON-8: إتلاف المواد على المشروع يقيّد 6300، فلازم يظهر في تكلفة
    # المشروع وإلا التقرير يقلّل التكلفة ويخفي تجاوز الميزانية.
    material_losses = _cut(
        _live_at_date(
            MaterialLoss.objects.filter(project=project),
            (MaterialLoss.Status.POSTED,),
            "loss_date",
            date_to,
            MaterialLoss.Status.REVERSED,
        ),
        "loss_date",
    ).aggregate(total=Sum("total_cost"))["total"] or Decimal("0")
    total_cost = _money(materials + direct + subcontractor + labor_cost + equipment_cost + material_losses)
    gross_profit = _money(revenue - total_cost)
    # الربح بعد التعديلات ببنود قائمة الدخل وحدها؛ بنود الميزانية
    # (خصم منبع/مقدمات) تظهر في adjustments_net ولا تخفض الربح.
    profit_after_adjustments = _money(gross_profit + adjustments_pnl_net)
    margin = _money(gross_profit * Decimal("100") / revenue if revenue > 0 else Decimal("0"))
    adjusted_margin = _money(
        profit_after_adjustments * Decimal("100") / adjusted_revenue if adjusted_revenue > 0 else Decimal("0")
    )
    # قيمة العقد بتاريخ التقرير: عقد لم يبدأ بعد لا يُحسب ضمن قيمة المشروع
    # حتى تاريخه، وإلا خرجت نسبة الفوترة أقل من الحقيقة.
    contracts_qs = project.contracts.filter(status__in=(Contract.Status.ACTIVE, Contract.Status.COMPLETED))
    if date_to is not None:
        contracts_qs = contracts_qs.filter(Q(start_date__isnull=True) | Q(start_date__lte=date_to))
    contract_value = contracts_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    billed_pct = _money(revenue * Decimal("100") / contract_value if contract_value > 0 else Decimal("0"))
    # بند ٧٩ — EAC/ETC من الالتزامات الموقّعة: عقود باطن سارية لم تُستهلك
    # بالكامل بعد (المتبقي = قيمة العقد − المعتمد − المدفوع بلا شهادة).
    active_contracts = project.subcontractor_contracts.filter(status=SubcontractorContract.Status.ACTIVE)
    if date_to is not None:
        active_contracts = active_contracts.filter(Q(start_date__isnull=True) | Q(start_date__lte=date_to))
    active_contracts = list(active_contracts)
    certified_by_contract = {}
    unlinked_by_contract = {}
    if active_contracts:
        certified_by_contract = {
            row["contract_id"]: _money(row["total"] or Decimal("0"))
            for row in _live_at_date(
                SubcontractorCertificate.objects.filter(contract__in=active_contracts),
                (SubcontractorCertificate.Status.APPROVED,),
                "certificate_date",
                date_to,
                SubcontractorCertificate.Status.REVERSED,
            )
            .values("contract_id")
            .annotate(total=Sum("amount"))
        }
        unlinked_by_contract = {
            row["contract_id"]: _money((row["cash"] or Decimal("0")) + (row["held"] or Decimal("0")))
            for row in _cut(
                SubcontractorPayment.objects.filter(
                    contract__in=active_contracts,
                    status=SubcontractorPayment.Status.POSTED,
                    certificate__isnull=True,
                ),
                "payment_date",
            )
            .values("contract_id")
            .annotate(cash=Sum("amount"), held=Sum("retention_held"))
        }
    remaining_commitment = Decimal("0")
    for contract in active_contracts:
        spent = certified_by_contract.get(contract.pk, Decimal("0")) + unlinked_by_contract.get(
            contract.pk, Decimal("0")
        )
        remaining_commitment += max(Decimal("0"), _money(_money(contract.amount) - spent))
    estimate_to_complete = _money(remaining_commitment)
    estimate_at_completion = _money(total_cost + estimate_to_complete)
    forecast_variance = _money(_money(project.budget or Decimal("0")) - estimate_at_completion)
    return {
        "project_id": project.pk,
        "project_name": project.name,
        "budget": _money(project.budget),
        "contract_value": _money(contract_value),
        "revenue": _money(revenue),
        "adjustments_additions": additions,
        "adjustments_deductions": deductions,
        "adjustments_net": adjustments_net,
        "adjustments_pnl_net": adjustments_pnl_net,
        "adjustments_balance_sheet_net": _money(adjustments_net - adjustments_pnl_net),
        "adjusted_revenue": adjusted_revenue,
        "billed_pct": billed_pct,
        "retention_held": _money(retention_held),
        "retention_released": _money(retention_rel),
        "retention_remaining": _money(retention_held - retention_rel),
        "collectible": _money(collectible),
        "collected": _money(collected),
        "outstanding": _money(collectible - collected),
        "materials_cost": _money(materials),
        "material_losses_cost": _money(material_losses),
        "direct_expenses": _money(direct),
        "subcontractor_cost": _money(subcontractor),
        "labor_cost": labor_cost,
        "equipment_cost": equipment_cost,
        "subcontractor_certified": _money(certified),
        # بند ١٩١ — الأساس مقصود: تكلفة مقاول الباطن إجمالي قيمة الشهادة قبل
        # الخصم من المنبع. الخصم التزام على الشركة تجاه مصلحة الضرائب (دائن
        # على حساب الخصم عند الاعتماد) لا تخفيض لتكلفة المقاول؛ خصمه من
        # التكلفة يخفّضها ويضخّم الربح. رصيد الالتزام يظهر في كشف التزاماتها.
        "subcontractor_cost_basis": "إجمالي شهادة مقاول الباطن قبل الخصم من المنبع — الخصم التزام منفصل",
        "total_cost": total_cost,
        "gross_profit": gross_profit,
        "profit_after_adjustments": profit_after_adjustments,
        "margin_pct": margin,
        "adjusted_margin_pct": adjusted_margin,
        "budget_variance": _money(project.budget - total_cost),
        "over_budget": bool(project.budget and project.budget > 0 and total_cost > project.budget),
        "estimate_to_complete": estimate_to_complete,
        "estimate_at_completion": estimate_at_completion,
        "forecast_variance": forecast_variance,
        "date_to": str(date_to) if date_to is not None else "",
    }


# ---------------------------------------------------------------------------
# الدفعات المقدمة على عقود المقاولات
# ---------------------------------------------------------------------------


def contract_advance_remaining(contract) -> Decimal:
    """المتبقي من الدفعات المقدمة المرحّلة على العقد (غير المسترد)."""
    if contract is None:
        return Decimal("0.00")
    advances = ContractAdvance.objects.filter(contract=contract, status=ContractAdvance.Status.POSTED)
    total = advances.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    recovered = ContractAdvanceRecovery.objects.filter(
        advance__in=advances,
        status=ContractAdvanceRecovery.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    refunded = ContractAdvanceRefund.objects.filter(advance__in=advances, reversed=False).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0")
    remaining = _money(Decimal(total) - Decimal(recovered) - Decimal(refunded))
    return remaining if remaining > 0 else Decimal("0.00")


def assert_contract_finally_billed(contract, *, label="إنهاء العقد") -> None:
    """بوابة الإغلاق الختامية (بند ٦٨): لا يُنهى عقد بلا مستخلص ختامي معتمَد.

    بلا مستخلص ختامي يُغلق العقد على أعمال لم تُستخلص: البنود المنفَّذة بعد
    آخر مستخلص جزئي تبقى بلا إيراد ولا محجوز، والمحجوز لا يُفرَج عنه، فيُقفل
    العقد ورصيده في 1100 لا يطابق ما نُفِّذ فعلًا.
    """
    final = (
        contract.billings.filter(
            kind=ProgressBilling.Kind.FINAL,
            status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
        )
        .order_by("-billing_date")
        .first()
    )
    if final is None:
        raise ValueError(
            f"لا يمكن {label} قبل مستخلص ختامي معتمَد — أنشئ المستخلص الختامي واعتمده أولًا "
            "(المستخلص الجزئي لا يقفل حساب العقد)."
        )
    return None


def assert_contract_advances_settled(contract, *, label="إغلاق العقد") -> Decimal:
    """بوابة إغلاق العقد: لا إنهاء/إلغاء وعليه مقدمة غير مسوّاة في 2140.

    العقد يُغلق بمنفَّذ أقل من قيمته فلا يبلغ المستخلص الختامي، وتبقى
    حصة من المقدمة معلقة في 2140 للأبد بلا مستند. البوابة تمنع الإغلاق
    حتى تُرد المتبقي أو تُعكس الدفعة نفسها.
    """
    remaining = contract_advance_remaining(contract)
    if remaining > 0:
        raise ValueError(
            f"على العقد دفعة مقدمة غير مسوّاة ({remaining}) في حساب 2140 — "
            f"ردّ المتبقي بمستند رد من الدفعة المقدمة أو اعكس الدفعة قبل {label}."
        )
    return remaining


@transaction.atomic
@audited(
    action="post",
    resource_type="contract_advance",
    document=ContractAdvance,
    fields=CONTRACT_ADVANCE_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
    details=contract_advance_created,
)
def create_contract_advance(
    *,
    company,
    contract,
    treasury_account,
    advance_date,
    amount,
    recovery_rate=None,
    branch=None,
    notes="",
    user=None,
    branch_scope=None,
) -> ContractAdvance:
    """دفعة مقدمة على عقد مقاولات: مدين الخزينة/البنك / دائن 2140.

    لا تمس إيرادًا ولا ذمة عميل، وتُسترد لاحقًا من المستخلصات بنسبة
    `recovery_rate` من قيمة كل مستخلص معتمد. مجموع الدفعات المقدمة على
    العقد لا يتجاوز قيمته.
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الدفعة المقدمة يجب أن يكون أكبر من صفر.")
    contract = (
        Contract.objects.select_for_update(of=("self",))
        .select_related("project", "project__branch")
        .get(pk=contract.pk, company=company)
    )
    _require_company(company, contract.project, "مشروع العقد")
    _require_branch_scope(contract.project.branch, branch_scope, "دفعة مقدمة على العقد")
    if contract.status == Contract.Status.CANCELLED:
        raise ValueError("لا دفعة مقدمة على عقد ملغى.")
    if branch is None:
        branch = contract.project.branch
    if branch is not None:
        if branch.company_id != company.pk:
            raise ValueError("فرع الدفعة المقدمة لا يتبع هذه الشركة.")
        if contract.project.branch_id is not None and branch.pk != contract.project.branch_id:
            raise ValueError("فرع الدفعة المقدمة لا يطابق فرع المشروع — سجّلها على فرع المشروع.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if branch is not None and treasury_account.branch_id is not None and treasury_account.branch_id != branch.pk:
        raise ValueError("حساب الخزينة من فرع آخر — اختر خزينة من فرع المشروع.")
    advance_date = assert_not_future(advance_date, label="تاريخ الدفعة المقدمة")
    rate = _money(recovery_rate if recovery_rate is not None else Decimal("10.00"))
    if rate < 0 or rate > 100:
        raise ValueError("نسبة استرداد الدفعة المقدمة يجب أن تكون بين 0 و 100.")
    contract_amount = _money(contract.amount or Decimal("0"))
    if contract_amount <= 0:
        raise ValueError("قيمة العقد صفر — لا دفعة مقدمة على عقد بلا قيمة.")
    # لا محل لاسترداد دفعة جديدة إذا لم يبقَ عمل يُفوتر: المقدمة كانت
    # ستبقى في 2140 بلا مستخلص يستردها.
    invoiced = ProgressBilling.objects.filter(
        contract=contract,
        status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    if _money(Decimal(invoiced)) >= contract_amount:
        raise ValueError("العقد مكتمل الفواتير — لا دفعة مقدمة تُسترد من مستخلصات متبقية.")
    already = ContractAdvance.objects.filter(
        contract=contract,
        status=ContractAdvance.Status.POSTED,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    projected = _money(Decimal(already) + amount)
    if contract_amount > 0 and projected > contract_amount:
        raise ValueError(f"مجموع الدفعات المقدمة على العقد ({projected}) يتجاوز قيمة العقد ({contract_amount}).")
    assert_posting_date_order(
        company,
        ContractAdvance,
        "advance_date",
        advance_date,
        posted_q=Q(status=ContractAdvance.Status.POSTED),
        label="دفعة مقدمة على عقد",
    )
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=amount,
        transaction_date=advance_date,
        description=f"دفعة مقدمة على عقد {document_label(contract)} — {contract.title}",
        counterpart_account=customer_advance_account(company),
        created_by=user,
        branch=branch,
    )
    return ContractAdvance.objects.create(
        company=company,
        branch=branch,
        contract=contract,
        number=_next_number(company, "contract_advance_counter", "CADV"),
        advance_date=advance_date,
        amount=amount,
        recovery_rate=rate,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        status=ContractAdvance.Status.POSTED,
        notes=notes,
        created_by=user,
    )


@transaction.atomic
@audited(
    action="reverse",
    resource_type="contract_advance",
    document=ContractAdvance,
    source="advance_id",
    fields=CONTRACT_ADVANCE_AUDIT_FIELDS,
    label_field="number",
    details=contract_advance_reversed,
)
def reverse_contract_advance(advance_id, *, company, actor=None, branch_scope=None) -> ContractAdvance:
    """عكس دفعة مقدمة: مرفوض إن استُردّ منها شيء في مستخلص معتمد."""
    advance = (
        ContractAdvance.objects.select_for_update(of=("self",))
        .select_related("contract", "contract__project", "treasury_transaction")
        .get(pk=advance_id, company=company)
    )
    _require_branch_scope(advance.branch, branch_scope, "عكس الدفعة المقدمة")
    if advance.status != ContractAdvance.Status.POSTED:
        raise ValueError("لا توجد دفعة مقدمة مرحّلة لعكسها.")
    if advance.recoveries.filter(status=ContractAdvanceRecovery.Status.POSTED).exists():
        raise ValueError("الدفعة المقدمة استُردّت في مستخلصات معتمدة — اعكس المستخلصات أولًا.")
    if advance.refunds.filter(reversed=False).exists():
        raise ValueError("الدفعة المقدمة رُدّ منها جزء — اعكس مستند الرد أولًا ثم اعكس الدفعة.")
    if advance.treasury_transaction is None:
        raise ValueError("الدفعة المقدمة بلا حركة خزينة مرحّلة.")
    reverse_treasury_transaction(advance.treasury_transaction, created_by=actor, from_document=True)
    advance.status = ContractAdvance.Status.REVERSED
    advance.save(update_fields=("status",))
    return advance


@transaction.atomic
@audited(
    action="refund",
    resource_type="contract_advance",
    document=ContractAdvance,
    source="advance_id",
    fields=CONTRACT_ADVANCE_AUDIT_FIELDS,
    label_field="number",
    details=contract_advance_refunded,
)
def refund_contract_advance(
    advance_id,
    *,
    company,
    amount=None,
    refund_date=None,
    treasury_account=None,
    notes="",
    user=None,
    branch_scope=None,
) -> ContractAdvanceRefund:
    """رد/تسوية المتبقي من دفعة مقدمة: مدين 2140 / دائن الخزينة.

    المتبقي هو ما لم يُسترد في مستخلصات معتمدة ولم يُرد سابقًا. الافتراضي
    ردّه كله، فلا تبقى في 2140 حصة معلقة بعد إغلاق عقد بمنفَّذ أقل من
    قيمته. لا يمس الإيراد ولا ذمة العميل — تخفيض لالتزام الإيراد المقدم
    مقابل نقد خارج من الخزينة.
    """
    advance = (
        ContractAdvance.objects.select_for_update(of=("self",))
        .select_related("contract", "contract__project", "branch", "treasury_account")
        .get(pk=advance_id, company=company)
    )
    _require_company(company, advance.contract.project, "مشروع العقد")
    _require_branch_scope(advance.branch, branch_scope, "رد من الدفعة المقدمة")
    if advance.status != ContractAdvance.Status.POSTED:
        raise ValueError("الدفعة المقدمة معكوسة — لا رد منها.")
    remaining = advance.remaining_amount
    if remaining <= 0:
        raise ValueError("لا رصيد غير مسترد من الدفعة المقدمة — لا شيء يُرد.")
    amount = remaining if amount is None else _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ الرد يجب أن يكون أكبر من صفر.")
    if amount > remaining:
        raise ValueError(f"مبلغ الرد ({amount}) يتجاوز المتبقي غير المسترد من الدفعة ({remaining}).")
    treasury_account = treasury_account or advance.treasury_account
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if (
        advance.branch_id is not None
        and treasury_account.branch_id is not None
        and treasury_account.branch_id != advance.branch_id
    ):
        raise ValueError("حساب الخزينة من فرع آخر — اختر خزينة من فرع الدفعة المقدمة.")
    refund_date = assert_not_future(refund_date or clock_today(), label="تاريخ رد الدفعة المقدمة")
    if refund_date < advance.advance_date:
        raise ValueError("تاريخ الرد لا يسبق تاريخ الدفعة المقدمة.")
    accounts = _accounts(company)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=refund_date,
        description=(f"رد من دفعة مقدمة على عقد {document_label(advance.contract)} — {advance.contract.title}"),
        counterpart_account=accounts["advance"],
        created_by=user,
        branch=advance.branch,
    )
    return ContractAdvanceRefund.objects.create(
        advance=advance,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        amount=amount,
        refund_date=refund_date,
        notes=notes,
        created_by=user,
    )


@transaction.atomic
@audited(
    action="reverse",
    resource_type="contract_advance_refund",
    document=ContractAdvanceRefund,
    source="refund_id",
    fields=CONTRACT_ADVANCE_REFUND_AUDIT_FIELDS,
    log_document="result",
    label=advance_refund_label,
    details=contract_advance_refund_reversed,
)
def reverse_contract_advance_refund(refund_id, *, company, actor=None, branch_scope=None) -> ContractAdvanceRefund:
    """عكس مستند رد: حركة خزينة عكسية تعيد المبلغ إلى التزام 2140."""
    refund = (
        ContractAdvanceRefund.objects.select_for_update(of=("self",))
        .select_related("advance", "advance__contract", "advance__contract__project", "treasury_transaction")
        .get(pk=refund_id, advance__company=company)
    )
    _require_branch_scope(refund.advance.branch, branch_scope, "عكس رد الدفعة المقدمة")
    if refund.reversed:
        raise ValueError("مستند الرد معكوس بالفعل.")
    if refund.treasury_transaction is None:
        raise ValueError("مستند الرد بلا حركة خزينة مرحّلة.")
    reverse_treasury_transaction(refund.treasury_transaction, created_by=actor, from_document=True)
    refund.reversed = True
    refund.save(update_fields=("reversed",))
    return refund


@transaction.atomic
@audited(
    action="post",
    resource_type="contract_penalty_settlement",
    document=ContractPenaltySettlement,
    fields=PENALTY_SETTLEMENT_AUDIT_FIELDS,
    log_document="result",
    label_field="number",
    details=penalty_settlement_created,
)
def settle_late_penalty(
    *,
    company,
    contract,
    settlement_date,
    amount=None,
    notes="",
    user=None,
    branch_scope=None,
) -> ContractPenaltySettlement:
    """تسوية غرامة تأخير تجاوزت قيمة المستخلصات: مدين 4300 / دائن 1100.

    الغرامة التراكمية تُخصم من كل مستخلص بما لا يزيد على قيمة المنفَّذ
    فيه، فما زاد لا يجد مستخلصًا يستوعبه (عقد منتهٍ بلا مستخلصات كافية).
    التسوية تُثبته تخفيضًا لإيراد العقد مقابل رصيد دائن للعميل — يُرد أو
    يُخصم من مستحقات لاحقة — بدل أن يبقى غير مسجَّل. المبلغ الافتراضي هو
    الغرامة المتبقية كلها.
    """
    contract = (
        Contract.objects.select_for_update(of=("self",))
        .select_related("project", "project__branch")
        .get(pk=contract.pk, company=company)
    )
    _require_company(company, contract.project, "مشروع العقد")
    _require_branch_scope(contract.project.branch, branch_scope, "تسوية غرامة تأخير")
    settlement_date = assert_not_future(settlement_date, label="تاريخ تسوية غرامة التأخير")
    outstanding = late_penalty_outstanding(contract, settlement_date)["due"]
    if outstanding <= 0:
        raise ValueError("لا توجد غرامة تأخير متبقية على العقد — لا شيء يُسوّى.")
    amount = outstanding if amount is None else _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
    if amount > outstanding:
        raise ValueError(f"مبلغ التسوية ({amount}) يتجاوز الغرامة المتبقية ({outstanding}).")
    assert_posting_date_order(
        company,
        ContractPenaltySettlement,
        "settlement_date",
        settlement_date,
        posted_q=Q(status=ContractPenaltySettlement.Status.POSTED),
        label="تسوية غرامة تأخير",
    )
    accounts = _accounts(company)
    entry = post_journal(
        company=company,
        entry_date=settlement_date,
        description=f"تسوية غرامة تأخير عقد {document_label(contract)} — {contract.title}",
        lines=[
            {"account": accounts["revenue"], "debit": amount, "credit": Decimal("0")},
            {"account": accounts["receivable"], "debit": Decimal("0"), "credit": amount},
        ],
        source_type="contract_penalty_settlement",
        source_id=contract.pk,
        created_by=user,
        branch=contract.project.branch,
    )
    return ContractPenaltySettlement.objects.create(
        company=company,
        contract=contract,
        number=_next_number(company, "contract_penalty_counter", "CPEN"),
        settlement_date=settlement_date,
        amount=amount,
        journal_entry=entry,
        status=ContractPenaltySettlement.Status.POSTED,
        notes=notes,
        created_by=user,
    )


@transaction.atomic
@audited(
    action="reverse",
    resource_type="contract_penalty_settlement",
    document=ContractPenaltySettlement,
    source="settlement_id",
    fields=PENALTY_SETTLEMENT_AUDIT_FIELDS,
    label_field="number",
    details=penalty_settlement_reversed,
)
def reverse_late_penalty_settlement(
    settlement_id, *, company, actor=None, branch_scope=None
) -> ContractPenaltySettlement:
    """عكس تسوية غرامة تأخير بقيد عكسي — تعود الغرامة متبقية على العقد."""
    settlement = (
        ContractPenaltySettlement.objects.select_for_update(of=("self",))
        .select_related("contract", "contract__project", "journal_entry")
        .get(pk=settlement_id, company=company)
    )
    _require_branch_scope(settlement.contract.project.branch, branch_scope, "عكس تسوية غرامة تأخير")
    # قفل صف العقد: عكس التسوية يغيّر المخصوم من الغرامة، فلا يتزامن مع
    # اعتماد مستخلص يقرأ الرصيد نفسه.
    Contract.objects.select_for_update().filter(pk=settlement.contract_id).first()
    if settlement.status != ContractPenaltySettlement.Status.POSTED:
        raise ValueError("لا توجد تسوية مرحّلة لعكسها.")
    if settlement.journal_entry is None:
        raise ValueError("التسوية بلا قيد مرحّل.")
    reverse_journal(settlement.journal_entry, created_by=actor)
    settlement.status = ContractPenaltySettlement.Status.REVERSED
    settlement.save(update_fields=("status",))
    return settlement
