"""بند ٨٦ — حدود الخصم والاعتماد المالي.

الحد يُفرض على الخادم (بوابة الترحيل) لا في الواجهة: فاتورة خصمها فوق حد
السياسة بلا اعتماد معتمد تُرفض عند الترحيل. والاعتماد كان يمرّر أرقام
الطلب القديمة بلا إعادة حل المستند، فالمبلغ المعتمد يبقى غير مبلغ المستند.
الآن الاعتماد يعيد الحساب: زيادة المبلغ أو الخصم بعد الطلب ترفضه (المعتمِد
لم يرَها)، ونقص المبلغ يُصحّح رقم الطلب على المستند الحالي.
"""

from decimal import Decimal

from approvals.models import FinancialApprovalRequest
from approvals.services import approve_approval_request, create_approval_request, submit_approval_request
from approvals.tests import ApprovalTests

DOC = FinancialApprovalRequest.DocType


class DiscountApprovalRecomputeTests(ApprovalTests):
    def _request(self, invoice_id, reason="طلب اعتماد"):
        req = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice_id,
            user=self.user,
            reason=reason,
        )
        submit_approval_request(req, user=self.user)
        return req

    def test_discount_over_policy_is_refused_on_post_without_approval(self):
        self._set_policy(sales_max_discount_pct="10", sales_max_discount_amount="500")
        # 200 إجمالي البنود، خصم مستند 180 = 90% — فوق الحد.
        invoice = self._create_sales_invoice(discount_total="180")
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الخصم", str(resp.content, "utf-8"))

    def test_approved_request_covers_the_discount_and_posts(self):
        self._set_policy(sales_max_discount_pct="10", sales_max_discount_amount="500")
        invoice = self._create_sales_invoice(discount_total="180")
        req = self._request(invoice["id"], reason="خصم ٩٠٪ على العميل")
        approve_approval_request(req, user=self.approver)
        req.refresh_from_db()
        # الاعتماد يحمل خصم المستند الفعلي لا صفرًا.
        self.assertEqual(Decimal(req.discount_pct), Decimal("90.00"))
        self.assertEqual(Decimal(req.discount_amount), Decimal("180.00"))
        self.assertEqual(Decimal(req.requested_amount), Decimal("20.00"))
        self._approve_sales_invoice(invoice["id"])
        post = self._post_sales_invoice(invoice["id"])
        self.assertEqual(post.status_code, 200, post.content)

    def test_approval_recomputes_the_amount_when_the_document_shrank(self):
        invoice = self._create_sales_invoice()  # 2 × 100 = 200
        req = self._request(invoice["id"], reason="اعتماد مبلغ الفاتورة")
        self.assertEqual(Decimal(req.requested_amount), Decimal("200.00"))
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice['id']}/",
            {"lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        approve_approval_request(req, user=self.approver)
        req.refresh_from_db()
        # المبلغ المعتمد صار مبلغ المستند الآن لا لقطة وقت الطلب.
        self.assertEqual(Decimal(req.requested_amount), Decimal("100.00"))

    def test_approval_refused_when_document_grew_after_request(self):
        invoice = self._create_sales_invoice()  # 200
        req = self._request(invoice["id"], reason="اعتماد مبلغ الفاتورة")
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice['id']}/",
            {"lines": [{"product": self.product.pk, "quantity": "3", "price": "100"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        with self.assertRaises(ValueError) as ctx:
            approve_approval_request(req, user=self.approver)
        self.assertIn("تغيّر", str(ctx.exception))
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_approval_refused_when_discount_increased_after_request(self):
        invoice = self._create_sales_invoice()  # 200 بلا خصم
        req = self._request(invoice["id"], reason="اعتماد مبلغ الفاتورة")
        resp = self.client.patch(f"/api/retail/invoices/{invoice['id']}/", {"discount_total": "180"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        with self.assertRaises(ValueError) as ctx:
            approve_approval_request(req, user=self.approver)
        self.assertIn("الخصم", str(ctx.exception))
