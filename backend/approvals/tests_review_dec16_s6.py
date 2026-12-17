"""مراجعة 16 ديسمبر — القسم 6، البند 14 (86): الاعتمادات.

قبل الإصلاح: طلب اعتماد على فاتورة **مرحّلة** كان يُنشأ ويُعلَّم المستند
«مسودة» بلقطة حالته POSTED، وتعديل مسودة الطلب كان يفحص الحالة على نسخة
غير مقفولة ثم يحفظ (سباق مع الإرسال للاعتماد).
"""

from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request
from approvals.tests import ApprovalTests
from retail.models import SalesInvoice


class ApprovalOnPostedDocumentTests(ApprovalTests):
    def test_approval_request_on_a_posted_invoice_is_refused(self):
        invoice_id = self._create_sales_invoice()["id"]
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

        with self.assertRaises(ValueError):
            create_approval_request(
                self.company,
                doc_type="SALES_INVOICE",
                document_id=invoice_id,
                user=self.user,
                reason="اعتماد بعد الترحيل",
            )
        self.assertFalse(
            FinancialApprovalRequest.objects.filter(
                company=self.company, doc_type="SALES_INVOICE", document_id=invoice_id
            ).exists()
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_pending_request_cannot_be_edited(self):
        invoice_id = self._create_sales_invoice()["id"]
        req = create_approval_request(
            self.company,
            doc_type="SALES_INVOICE",
            document_id=invoice_id,
            user=self.user,
            reason="سبب الاعتماد",
        )
        req.status = FinancialApprovalRequest.Status.PENDING
        req.save(update_fields=["status"])
        resp = self.client.patch(f"/api/approvals/requests/{req.pk}/", {"reason": "تعديل بعد الإرسال"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.reason, "سبب الاعتماد")


class DiscountPolicyIgnoredTypesTests(ApprovalTests):
    """حدود خصم فاتورة الشراء/أمر الشراء/دفعة المورد: مخفية ومتجاهَلة —
    الأنواع دي مالهاش حقل خصم في النظام، فحدّها لا يحظر شيئًا."""

    def test_purchase_cap_sent_to_the_api_is_ignored(self):
        resp = self.client.put(
            "/api/approvals/policy/",
            {"purchase_max_discount_pct": "5", "order_max_discount_pct": "4", "payment_max_discount_pct": "3"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["purchase_max_discount_pct"])
        self.assertIsNone(resp.data["order_max_discount_pct"])
        self.assertIsNone(resp.data["payment_max_discount_pct"])

    def test_sales_cap_still_applies(self):
        resp = self.client.put("/api/approvals/policy/", {"sales_max_discount_pct": "7"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(str(resp.data["sales_max_discount_pct"]), "7.00")
