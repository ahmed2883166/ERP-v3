"""مراجعة 14/12/2026 — الدفعة 9: مسارات الاعتماد.

- حذف/إرسال طلب يقرآن الحالة من نسخة قديمة بلا قفل: مسودة اعتُمدت للتوّ
  تُحذف، أو يُرجع APPROVED إلى PENDING.
- بوابة التنفيذ تقرأ الطلبات بلا قفل مشترك مع إنشاء الطلب.
- رفض صلاحية الاعتماد ValueError (400) بدل 403.
- مبلغ بصيغة علمية ضخمة يمرّ is_finite ويسقط في quantize (500).
"""

from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.exceptions import PermissionDenied

from approvals.models import FinancialApprovalRequest
from approvals.services import (
    approve_approval_request,
    delete_approval_request_draft,
    enforce_approval_gate,
    lock_document_approvals,
    parse_requested_amount,
    submit_approval_request,
)
from approvals.tests import make_company

DRAFT = FinancialApprovalRequest.Status.DRAFT
PENDING = FinancialApprovalRequest.Status.PENDING
APPROVED = FinancialApprovalRequest.Status.APPROVED


def make_request(company, user, status=DRAFT):
    return FinancialApprovalRequest.objects.create(
        company=company,
        doc_type=FinancialApprovalRequest.DocType.PURCHASE_INVOICE,
        document_id=99,
        document_number="PI-99",
        requested_amount=Decimal("100"),
        reason="سبب الاعتماد",
        status=status,
        requested_by=user,
    )


class RequestedAmountTests(SimpleTestCase):
    def test_huge_scientific_amount_rejected_not_500(self):
        # Decimal("1e999999") منتهٍ (is_finite) لكن quantize عليه يرفع
        # InvalidOperation — يجب أن يُرفض 400 قبل التقريب.
        with self.assertRaises(ValueError):
            parse_requested_amount("1e999999", total=Decimal("100"))

    def test_amount_over_document_total_rejected(self):
        with self.assertRaises(ValueError):
            parse_requested_amount("101", total=Decimal("100"))

    def test_valid_amount_is_rounded_to_cent(self):
        self.assertEqual(parse_requested_amount("100.005", total=Decimal("200")), Decimal("100.01"))


class StaleStateTests(TestCase):
    """نسخة قديمة في الذاكرة (DRAFT) والصف في القاعدة تغيّر — القرار من الصف المقفل."""

    def setUp(self):
        self.company, self.branch, self.user, self.approver, self.viewer = make_company()

    def test_delete_draft_after_approval_does_not_delete(self):
        req = make_request(self.company, self.user)
        stale = FinancialApprovalRequest.objects.get(pk=req.pk)
        FinancialApprovalRequest.objects.filter(pk=req.pk).update(status=APPROVED)
        with self.assertRaises(ValueError):
            delete_approval_request_draft(stale, user=self.user)
        self.assertTrue(FinancialApprovalRequest.objects.filter(pk=req.pk).exists())

    def test_submit_after_approval_does_not_reset_to_pending(self):
        req = make_request(self.company, self.user)
        stale = FinancialApprovalRequest.objects.get(pk=req.pk)
        FinancialApprovalRequest.objects.filter(pk=req.pk).update(status=APPROVED)
        with self.assertRaises(ValueError):
            submit_approval_request(stale, user=self.user)
        self.assertEqual(FinancialApprovalRequest.objects.get(pk=req.pk).status, APPROVED)


class ApproverPermissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, self.viewer = make_company()

    def test_missing_approve_permission_is_permission_denied(self):
        # رفض صلاحية = 403؛ ValueError كان يُترجم 400.
        req = make_request(self.company, self.user, status=PENDING)
        with self.assertRaises(PermissionDenied):
            approve_approval_request(req, user=self.viewer)


class DocumentLockTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, self.viewer = make_company()

    def test_advisory_lock_key_is_issued_on_postgres(self):
        calls = []

        class FakeCursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=None):
                calls.append((sql, params))

        class FakeConnection:
            vendor = "postgresql"

            def cursor(self):
                return FakeCursor()

        with mock.patch("approvals.services.connection", FakeConnection()):
            lock_document_approvals(self.company, "purchase_invoice", 5)

        self.assertEqual(len(calls), 1)
        self.assertIn("pg_advisory_xact_lock", calls[0][0])

    def test_gate_locks_the_document_before_reading_requests(self):
        with mock.patch("approvals.services.lock_document_approvals") as lock:
            enforce_approval_gate(self.company, "purchase_invoice", 5, Decimal("10"))
        lock.assert_called_once_with(self.company, "purchase_invoice", 5)
