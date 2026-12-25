"""بنود الصلاحيات والاعتمادات — دفعة ١٩ ديسمبر ٢٠٢٦.

ثلاثة عيوب في موديول الاعتمادات وواحد في مسار اعتماد فواتير البيع:

- L-016: تعديل مسودة بمبلغ غير صالح (``NaN`` أو ``1e999999``) كان يرد 500
  من مقارنة/حفظ لا من تحقق: الصفحة تنفجر بدل رسالة 400.
- M-034: مسودة طلب الاعتماد لم تكن ملك منشئها — أي حامل ``approvals:edit``
  يعدّلها ويرسلها، والمعتمِد يعدّل مسودة غيره ثم يعتمدها فيمرّ منع الاعتماد
  الذاتي بالاسم فقط.
- L-019: مستند بلا فرع (على مستوى الشركة) كان يعتمده معتمِد مقيّد بفرع واحد.
- M-033: اعتماد/رفض فاتورة بيع كانا يقرآن الحالة بلا قفل صف، فيفوز آخر حفظ
  على فاتورة اتُّخذ عليها قرار آخر وسُجِّل في التدقيق.
"""

from decimal import Decimal

from django.utils import timezone

from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request
from approvals.tests import ApprovalTests
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from retail.services import approve_sales_invoice, reject_sales_invoice

DOC = FinancialApprovalRequest.DocType


class ApprovalDraftOwnershipTests(ApprovalTests):
    """M-034 — المسودة ملك منشئها، والإرسال كذلك."""

    def _draft(self):
        invoice = self._create_sales_invoice()
        req = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice["id"],
            user=self.user,
            reason="خصم على عميل",
        )
        return invoice, req

    def test_other_user_with_edit_permission_cannot_change_the_draft(self):
        _invoice, req = self._draft()
        self.client.force_authenticate(user=self.approver)  # مدير يملك approvals:edit
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"reason": "سبب مكتوب بيد غير منشئه"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.reason, "خصم على عميل")

    def test_other_user_cannot_submit_the_draft(self):
        _invoice, req = self._draft()
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.DRAFT)

    def test_creator_still_edits_and_submits_his_own_draft(self):
        _invoice, req = self._draft()
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"reason": "سبب أوضح"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)


class ApprovalDraftAmountValidationTests(ApprovalTests):
    """L-016 — مبلغ مسودة غير صالح يرد 400 لا 500."""

    def _draft(self):
        invoice = self._create_sales_invoice()
        return create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice["id"],
            user=self.user,
            reason="اعتماد مبلغ",
        )

    def test_nan_amount_is_a_bad_request(self):
        req = self._draft()
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"requested_amount": "NaN"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_huge_amount_is_a_bad_request(self):
        req = self._draft()
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"requested_amount": "1e999999"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_amount_over_the_document_is_still_refused(self):
        req = self._draft()
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"requested_amount": "9999"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يتجاوز قيمة المستند", str(resp.content, "utf-8"))

    def test_valid_amount_is_saved(self):
        req = self._draft()
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"requested_amount": "150"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(Decimal(req.requested_amount), Decimal("150.00"))


class BranchlessDocumentApprovalTests(ApprovalTests):
    """L-019 — مستند بلا فرع لا يعتمده معتمِد مقيّد بفرع.

    الفرع صار إجباريًا على فاتورة البيع، فالمستند بلا فرع اليوم هو حركة
    خزينة على حساب خزينة بلا فرع (حساب على مستوى الشركة).
    """

    def setUp(self):
        super().setUp()
        # اليوم نفسه: السنة المالية الحالية مبنية في إعداد الشركة، وتاريخ
        # اليوم مسموح (الممنوع هو المستقبل).
        self.anchor_date = timezone.localdate()

    def _branchless_movement(self):
        from accounting.services import get_account
        from treasury.models import TreasuryAccount, TreasuryTransaction
        from treasury.services import post_treasury_transaction

        account = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة الشركة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=self.anchor_date,
            description="تمويل بلا فرع",
            branch=None,
        )

    def _pending_request(self):
        movement = self._branchless_movement()
        req = create_approval_request(
            self.company,
            doc_type=DOC.TREASURY_MOVEMENT,
            document_id=movement.pk,
            user=self.user,
            reason="حركة على مستوى الشركة",
        )
        req.status = FinancialApprovalRequest.Status.PENDING
        req.save(update_fields=["status"])
        return req

    def _branch_approver(self):
        """محاسب مسند لفرع واحد — يملك approvals:approve وبلا core:branch_all."""
        roles = seed_default_roles(self.company)
        user = User.objects.create_user(
            username="branch-approver",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, roles["accountant"], self.company, self.branch)
        return user

    def test_branch_scoped_approver_cannot_decide_on_a_branchless_document(self):
        req = self._pending_request()
        self.client.force_authenticate(user=self._branch_approver())
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_company_wide_approver_can_decide(self):
        req = self._pending_request()
        self.client.force_authenticate(user=self.approver)  # دور مدير: core:branch_all
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.APPROVED)

    def test_branch_scoped_approver_is_refused_by_the_service_itself(self):
        """L-019 — الحارس في الخدمة لا في العرض وحده.

        كان الحارس في `approvals/views.py` فقط، فأي مسار آخر ينادي
        `approve_approval_request` (أمر إداري، سكربت، إجراء جماعي جديد)
        يعتمد مستندًا على مستوى الشركة بصلاحية فرع.
        """
        from rest_framework.exceptions import PermissionDenied

        from approvals.services import approve_approval_request, reject_approval_request

        req = self._pending_request()
        approver = self._branch_approver()
        with self.assertRaises(PermissionDenied):
            approve_approval_request(req, user=approver)
        with self.assertRaises(PermissionDenied):
            reject_approval_request(req, user=approver, reason="قرار فرع على مستند الشركة")
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)
        self.assertIsNone(req.approved_by_id)


class SalesInvoiceDecisionRaceTests(ApprovalTests):
    """M-033 — قرار الاعتماد يُقرأ مقفولًا فلا يكتب فوق قرار آخر."""

    def _pending_invoice(self):
        invoice_id = self._create_sales_invoice()["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def test_approve_after_a_concurrent_reject_is_refused(self):
        invoice = self._pending_invoice()
        # نسخة قديمة في الذاكرة (كما يراها طلب متزامن قبل قرار الرفض).
        stale = SalesInvoice.objects.get(pk=invoice.pk)
        reject_sales_invoice(invoice, user=self.approver, reason="سعر خاطئ")
        with self.assertRaises(ValueError):
            approve_sales_invoice(stale, user=self.approver)
        fresh = SalesInvoice.objects.get(pk=invoice.pk)
        self.assertEqual(fresh.status, SalesInvoice.Status.REJECTED)
        self.assertIsNone(fresh.approved_by_id)

    def test_reject_after_a_concurrent_approve_is_refused(self):
        invoice = self._pending_invoice()
        stale = SalesInvoice.objects.get(pk=invoice.pk)
        approve_sales_invoice(invoice, user=self.approver)
        with self.assertRaises(ValueError):
            reject_sales_invoice(stale, user=self.approver, reason="متأخر")
        fresh = SalesInvoice.objects.get(pk=invoice.pk)
        self.assertEqual(fresh.status, SalesInvoice.Status.APPROVED)
        self.assertEqual(fresh.rejection_reason, "")
