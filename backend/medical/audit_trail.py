"""تدقيق مستندات العيادة/المستشفى — الحقول والتفاصيل لكل حدث.

نفس آلية المقاولات: `audit.decorators.audited` فوق دالة الخدمة، فحدث
الحالة (حجز/تأكيد/إلغاء/صرف روشتة/نتيجة تحليل/ترحيل فاتورة/تحصيل/
تقديم مطالبة/قرار تأمين/تسوية) يُكتب بمين ومستند ومبلغ ومن حالة إلى
حالة. القيود نفسها يسجّلها post_journal، فلا تكرار لها هنا.
"""

from .models import InsuranceClaim


def _money(value):
    return str(value) if value is not None else None


def _journal(instance):
    entry = getattr(instance, "journal_entry", None)
    return getattr(entry, "number", None) if entry is not None else None


APPOINTMENT_AUDIT_FIELDS = ("patient", "doctor", "department", "appointment_date", "duration_minutes", "status")

VISIT_AUDIT_FIELDS = ("branch", "number", "patient", "doctor", "visit_date", "diagnosis_code", "status")

PRESCRIPTION_AUDIT_FIELDS = ("visit", "status")

LAB_ORDER_AUDIT_FIELDS = ("visit", "kind", "test_name", "price", "status")

VISIT_INVOICE_AUDIT_FIELDS = (
    "branch",
    "visit",
    "number",
    "invoice_date",
    "examination_fee",
    "insurance_coverage_pct",
    "adjustments_total",
    "tax_total",
    "total_amount",
    "patient_share",
    "insurance_share",
    "status",
    "journal_entry",
)

VISIT_PAYMENT_AUDIT_FIELDS = ("branch", "invoice", "treasury_account", "kind", "payment_date", "amount", "status")

INSURANCE_OPENING_AUDIT_FIELDS = (
    "branch",
    "patient",
    "insurance_company",
    "policy_number",
    "amount",
    "as_of_date",
    "status",
    "journal_entry",
)

INSURANCE_CLAIM_AUDIT_FIELDS = (
    "invoice",
    "number",
    "insurance_company",
    "policy_number",
    "claimed_amount",
    "approved_amount",
    "status",
    "submitted_date",
    "decision_date",
    "resubmission_count",
    "settlement_date",
    "journal_entry",
)


def appointment_label(before, after, result):
    return f"موعد — {result.patient.name} {result.appointment_date:%Y-%m-%d %H:%M}"


def prescription_label(before, after, result):
    return f"صرف روشتة — زيارة {result.visit.number}"


def payment_label(before, after, result):
    return f"تحصيل — فاتورة {result.invoice.number}"


def payment_created(before, after, result):
    return {
        "invoice": result.invoice_id,
        "invoice_number": result.invoice.number,
        "amount": _money(result.amount),
        "kind": result.kind,
        "treasury_transaction": result.treasury_transaction_id,
        "invoice_status_before": (before or {}).get("status"),
        "invoice_status_after": (after or {}).get("status"),
    }


def invoice_posted(before, after, result):
    return {
        "visit": result.visit_id,
        "total_amount": _money(result.total_amount),
        "patient_share": _money(result.patient_share),
        "insurance_share": _money(result.insurance_share),
        "journal_entry": _journal(result),
    }


def claim_created(before, after, result):
    return {
        "invoice": result.invoice_id,
        "invoice_number": result.invoice.number,
        "claimed_amount": _money(result.claimed_amount),
        "status": result.status,
    }


def claim_decided(before, after, result):
    return {
        "invoice": result.invoice_id,
        "claimed_amount": _money(result.claimed_amount),
        "approved_amount": _money(result.approved_amount),
        "decision_notes": result.decision_notes,
        "journal_entry": _journal(result),
    }


def claim_settled(before, after, result):
    return {
        "event": "settle",
        "invoice": result.invoice_id,
        "approved_amount": _money(result.approved_amount),
        "settlement_date": str(result.settlement_date or ""),
        "journal_entry": _journal(result),
    }


def claim_decision_action(before, after, result):
    """قرار التأمين: رفض صريح يُسجَّل رفضًا، وما عداه اعتماد."""
    return "reject" if result.status == InsuranceClaim.Status.REJECTED else "approve"
