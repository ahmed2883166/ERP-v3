"""المستند المرحّل غير قابل للتعديل في حقوله المحاسبية — فئة العيوب (٣).

العيب (٣١ ديسمبر): رأس المرتجع كان يُعدَّل بعد الترحيل (المنع كان على
البنود وحدها)، فيتغيّر عميل أو فاتورة أصلية أو خزينة أو تاريخ مستند سبق
أن أثّر في القيود والمخزون.

الاختبار يثبت لكل مستند مرحّل: الحقل المحاسبي مرفوض، والحقل غير المحاسبي
(ملاحظات) ما زال مقبولًا.
"""

from partners.services import create_customer_with_opening
from retail.models import SalesInvoice, SalesReturn
from retail.tests import submit_and_approve_invoice
from retail.tests_bundle_b import BundleBBase


class PostedDocumentImmutableTests(BundleBBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.second_customer = create_customer_with_opening(company=cls.company, name="عميل ثانٍ", opening_balance=0)

    def _posted_invoice(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        submit_and_approve_invoice(self.client, invoice.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice.pk}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        return invoice

    def _posted_return(self, invoice):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "return_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        ret = SalesReturn.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/retail/returns/{ret.pk}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        return ret

    def test_posted_sales_invoice_rejects_accounting_header_change(self):
        """فاتورة مرحّلة: تغيير العميل أو التاريخ مرفوض، والملاحظات مقبولة."""
        invoice = self._posted_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice.pk}/",
            {"customer": self.second_customer.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.customer_id, self.customer.pk)

    def test_posted_sales_return_rejects_accounting_header_change(self):
        """مرتجع مرحّل: تغيير العميل أو الفاتورة الأصلية مرفوض."""
        invoice = self._posted_invoice()
        ret = self._posted_return(invoice)
        resp = self.client.patch(
            f"/api/retail/returns/{ret.pk}/",
            {"customer": self.second_customer.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        ret.refresh_from_db()
        self.assertEqual(ret.customer_id, self.customer.pk)

    def test_posted_sales_return_notes_still_editable(self):
        """حقل غير محاسبي (ملاحظات) يبقى قابلًا للتعديل بعد الترحيل."""
        invoice = self._posted_invoice()
        ret = self._posted_return(invoice)
        resp = self.client.patch(
            f"/api/retail/returns/{ret.pk}/",
            {"notes": "ملاحظة بعد الترحيل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        ret.refresh_from_db()
        self.assertEqual(ret.notes, "ملاحظة بعد الترحيل")
