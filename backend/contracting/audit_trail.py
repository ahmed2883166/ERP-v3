"""تدقيق مستندات المقاولات — الحقول والتفاصيل التي يحملها كل حدث.

كل حدث تدقيق في هذا الموديول يُكتب عبر `audit.decorators.audited` فوق
دالة الخدمة نفسها (داخل معاملتها)، فلا يُنسى حدث عند تعديل مسار قائم،
وأي دالة تعديل جديدة بلا تسجيل تُفشل اختبار التغطية (audit/tests_coverage.py).

ما يُسجَّل في كل حدث:
- مين: المستخدم الممرَّر للخدمة (actor / user).
- إيه: نوع المستند ورقمه (المستخلص، الشهادة، التحصيل، الدفعة...).
- أنهي شركة/فرع: من وسيط company ومن حقل branch في اللقطة.
- القيمة: المبالغ في اللقطة، وstatus_from / status_to عند تغيّر الحالة.
- قبل ← بعد: قائمة changes للحقول التي تغيّرت فعلًا.

قيد الترحيل نفسه يسجّله post_journal (نوع journal_entry / post) — هنا
حدث الحالة والقرار وحده، بلا تكرار للقيد.
"""

from .models import RetentionRelease

# --- حقول اللقطة لكل مستند ------------------------------------------------

PROJECT_AUDIT_FIELDS = ("branch", "name", "client", "location", "start_date", "end_date", "budget", "status")

CONTRACT_AUDIT_FIELDS = (
    "project",
    "number",
    "title",
    "amount",
    "retention_rate",
    "start_date",
    "end_date",
    "status",
)

BOQ_ITEM_AUDIT_FIELDS = ("project", "code", "description", "unit", "quantity", "unit_price")

SUBCONTRACTOR_AUDIT_FIELDS = ("supplier", "name", "phone", "specialty", "tax_number", "is_active")

SUBCONTRACTOR_CONTRACT_AUDIT_FIELDS = (
    "subcontractor",
    "project",
    "number",
    "title",
    "amount",
    "retention_rate",
    "start_date",
    "end_date",
    "status",
)

SUBCONTRACTOR_CONTRACT_LINE_AUDIT_FIELDS = ("contract", "boq_item", "description", "unit", "quantity", "unit_price")

CERTIFICATE_AUDIT_FIELDS = (
    "contract",
    "number",
    "certificate_date",
    "amount",
    "retention_amount",
    "status",
    "journal_entry",
)

SUBCONTRACTOR_PAYMENT_AUDIT_FIELDS = (
    "branch",
    "contract",
    "certificate",
    "treasury_account",
    "number",
    "payment_date",
    "amount",
    "retention_held",
    "status",
)

BILLING_AUDIT_FIELDS = (
    "project",
    "contract",
    "number",
    "billing_date",
    "retention_rate",
    "amount",
    "late_penalty_amount",
    "advance_deducted",
    "retention_amount",
    "net_amount",
    "tax_rate",
    "adjustments_total",
    "tax_total",
    "status",
    "journal_entry",
)

CONTRACT_ADVANCE_AUDIT_FIELDS = (
    "branch",
    "contract",
    "number",
    "advance_date",
    "amount",
    "recovery_rate",
    "treasury_account",
    "status",
)

CONTRACT_ADVANCE_REFUND_AUDIT_FIELDS = ("advance", "treasury_account", "amount", "refund_date", "reversed")

PENALTY_SETTLEMENT_AUDIT_FIELDS = ("contract", "number", "settlement_date", "amount", "status", "journal_entry")
BILLING_LINE_AUDIT_FIELDS = ("billing", "boq_item", "executed_quantity", "unit_price")

COLLECTION_AUDIT_FIELDS = ("branch", "billing", "treasury_account", "number", "collection_date", "amount", "status")

RETENTION_RELEASE_AUDIT_FIELDS = ("billing", "release_date", "amount", "status")

MATERIAL_ISSUE_AUDIT_FIELDS = (
    "branch",
    "project",
    "product",
    "number",
    "quantity",
    "unit_cost",
    "total_cost",
    "issue_date",
    "status",
)

DIRECT_EXPENSE_AUDIT_FIELDS = (
    "branch",
    "project",
    "treasury_account",
    "number",
    "description",
    "amount",
    "expense_date",
    "status",
)

ADJUSTMENT_ITEM_AUDIT_FIELDS = (
    "customer",
    "name",
    "kind",
    "calc_type",
    "value",
    "account",
    "tax_rate",
    "apply_by_default",
    "is_active",
    "sort_order",
)

ADJUSTMENT_AUDIT_FIELDS = ("billing", "item", "name", "kind", "amount", "account", "tax_rate")


def _money(value):
    return str(value) if value is not None else None


def _journal(instance):
    entry = getattr(instance, "journal_entry", None)
    return getattr(entry, "number", None) if entry is not None else None


# --- تفاصيل إضافية لكل حدث ------------------------------------------------


def certificate_created(before, after, result):
    return {
        "contract": result.contract_id,
        "contract_number": result.contract.display_number,
        "amount": _money(result.amount),
        "status": result.status,
    }


def certificate_approved(before, after, result):
    return {
        "contract": result.contract_id,
        "contract_number": result.contract.display_number,
        "amount": _money(result.amount),
        "retention_amount": _money(result.retention_amount),
        "net_payable": _money(result.amount - (result.retention_amount or 0)),
        "journal_entry": _journal(result),
    }


def subcontractor_payment_created(before, after, result):
    return {
        "contract": result.contract_id,
        "contract_number": result.contract.display_number,
        "certificate": result.certificate_id,
        "amount": _money(result.amount),
        "retention_held": _money(result.retention_held),
        "treasury_transaction": result.treasury_transaction_id,
        "status": result.status,
    }


def subcontractor_payment_reversed(before, after, result):
    return {
        "contract": result.contract_id,
        "amount": _money(result.amount),
        "retention_held": _money(result.retention_held),
        "reversal_transaction": result.reversal_transaction_id,
    }


def billing_approved(before, after, result):
    return {
        "project": result.project_id,
        "contract": result.contract_id,
        "gross": _money(result.amount),
        "retention_amount": _money(result.retention_amount),
        "net_amount": _money(result.net_amount),
        "adjustments_total": _money(result.adjustments_total),
        "tax_total": _money(result.tax_total),
        "journal_entry": _journal(result),
    }


def billing_reversed(before, after, result):
    return {"project": result.project_id, "net_amount": _money(result.net_amount)}


def billing_was_collected(before, after, result):
    billing_status_before = (before or {}).get("status")
    return {
        "billing": result.billing_id,
        "billing_number": result.billing.display_number,
        "amount": _money(result.amount),
        "treasury_transaction": result.treasury_transaction_id,
        "billing_status_before": billing_status_before,
        "billing_status_after": (after or {}).get("status"),
    }


def billing_collection_reversed(before, after, result):
    return {
        "billing": result.billing_id,
        "billing_number": result.billing.display_number,
        "amount": _money(result.amount),
        "reversal_transaction": result.reversal_transaction_id,
    }


def retention_release_created(before, after, result):
    return {
        "billing": result.billing_id,
        "billing_number": result.billing.display_number,
        "amount": _money(result.amount),
        "retention_remaining": _money((result.billing.retention_amount or 0) - _released_total(result.billing)),
        "journal_entry": _journal(result),
    }


def _released_total(billing):
    from django.db.models import Sum

    return (
        RetentionRelease.objects.filter(billing=billing, status=RetentionRelease.Status.POSTED).aggregate(
            total=Sum("amount")
        )["total"]
        or 0
    )


def retention_release_reversed(before, after, result):
    return {
        "billing": result.billing_id,
        "billing_number": result.billing.display_number,
        "amount": _money(result.amount),
    }


def material_issue_posted(before, after, result):
    return {
        "project": result.project_id,
        "product": result.product_id,
        "quantity": _money(result.quantity),
        "total_cost": _money(result.total_cost),
        "journal_entry": _journal(result),
    }


def material_issue_reversed(before, after, result):
    return {
        "project": result.project_id,
        "product": result.product_id,
        "quantity": _money(result.quantity),
        "total_cost": _money(result.total_cost),
    }


def direct_expense_created(before, after, result):
    return {
        "project": result.project_id,
        "amount": _money(result.amount),
        "treasury_transaction": result.treasury_transaction_id,
        "status": result.status,
    }


def direct_expense_reversed(before, after, result):
    return {
        "project": result.project_id,
        "amount": _money(result.amount),
        "reversal_transaction": result.reversal_transaction_id,
    }


def adjustments_applied(before, after, result):
    return {
        "adjustments": [
            {"name": item.name, "kind": item.kind, "amount": _money(item.amount), "account": item.account_id}
            for item in (result or [])
        ],
        "adjustments_total": _money((after or {}).get("adjustments_total")),
    }


def retention_release_label(before, after, result):
    return f"إفراج محجوز — مستخلص {(after or {}).get('number', '')}".strip()


def retention_release_doc_label(before, after, result):
    return f"إفراج محجوز — مستخلص {result.billing.display_number}"


def contract_advance_created(before, after, result):
    return {
        "contract": result.contract_id,
        "contract_number": result.contract.display_number,
        "amount": _money(result.amount),
        "recovery_rate": _money(result.recovery_rate),
        "treasury_transaction": result.treasury_transaction_id,
        "status": result.status,
    }


def contract_advance_reversed(before, after, result):
    return {
        "contract": result.contract_id,
        "amount": _money(result.amount),
        "status_from": (before or {}).get("status"),
        "status_to": result.status,
    }


def contract_advance_refunded(before, after, result):
    return {
        "contract": result.advance.contract_id,
        "advance": result.advance_id,
        "advance_number": result.advance.display_number,
        "amount": _money(result.amount),
        "treasury_transaction": result.treasury_transaction_id,
        "remaining_after": _money(result.advance.remaining_amount),
    }


def contract_advance_refund_reversed(before, after, result):
    return {
        "contract": result.advance.contract_id,
        "advance": result.advance_id,
        "advance_number": result.advance.display_number,
        "amount": _money(result.amount),
        "remaining_after": _money(result.advance.remaining_amount),
    }


def advance_refund_label(before, after, result):
    return f"رد من دفعة مقدمة — {result.advance.display_number}"


def penalty_settlement_created(before, after, result):
    return {
        "contract": result.contract_id,
        "contract_number": result.contract.display_number,
        "amount": _money(result.amount),
        "journal_entry": _journal(result),
        "status": result.status,
    }


def penalty_settlement_reversed(before, after, result):
    return {
        "contract": result.contract_id,
        "amount": _money(result.amount),
        "status_from": (before or {}).get("status"),
        "status_to": result.status,
    }
