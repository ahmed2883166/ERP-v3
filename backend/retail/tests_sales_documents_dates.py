"""مستندات البيع بلا تاريخ: تُحفظ بتاريخ اليوم بدل رفضها.

شاشة «فاتورة بيع جديدة» لم يكن فيها حقل تاريخ أصلًا، والخادم يطلب
`invoice_date` — فلا تُسجَّل فاتورة بيع واحدة من الشاشة. الآن التاريخ
اختياري في المسلسل ويُؤخذ تاريخ اليوم عند الإنشاء، والشاشة تعرضه بقيمة
اليوم وقابلًا للتعديل. نفس القاعدة لأمر البيع وعرض السعر والمرتجع.
"""

import datetime

from retail.models import SalesInvoice, SalesOrder, SalesQuotation, SalesReturn

from .tests_bundle_b import BundleBBase


class SalesDocumentsDefaultDateTests(BundleBBase):
    def _invoice_body(self):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CASH",
            "treasury_account": self.cash.pk,
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }

    def test_invoice_without_date_takes_today(self):
        resp = self.client.post("/api/retail/invoices/", self._invoice_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.invoice_date, datetime.date.today())

    def test_invoice_keeps_sent_date(self):
        body = self._invoice_body()
        body["invoice_date"] = "2026-01-15"
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=resp.data["id"]).invoice_date, datetime.date(2026, 1, 15))

    def test_quotation_without_date_takes_today(self):
        resp = self.client.post(
            "/api/retail/quotations/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesQuotation.objects.get(pk=resp.data["id"]).quotation_date, datetime.date.today())

    def test_order_without_date_takes_today(self):
        resp = self.client.post(
            "/api/retail/orders/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesOrder.objects.get(pk=resp.data["id"]).order_date, datetime.date.today())

    def test_return_without_date_takes_today(self):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesReturn.objects.get(pk=resp.data["id"]).return_date, datetime.date.today())
