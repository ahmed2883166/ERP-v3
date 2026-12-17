"""مراجعة 14/12/2026 — سعر المرتجع، وبيع نقطة بيع فاشل.

1) مرتجع بسعر حر: بند بِيع بـ100 كان يُردّ بـ1000 (سعر الوحدة يأتي من
   الطلب بلا سقف) فيخرج نقدًا أكثر مما دخل. الآن: سعر بند المرتجع لا
   يتجاوز سعر بند الفاتورة الأصلية.
2) pos_sale ينشئ الفاتورة ثم يتحقق من المخزون والترحيل؛ فشل الترحيل كان
   يترك مسودة فاتورة محفوظة، لأن العرض يمسك ValueError ويرد 400، والطلب
   يُثبَّت (ATOMIC_REQUESTS يتراجع بالاستثناء لا بالرد). الآن: pos_sale
   معاملة واحدة تُلغى كاملة عند الفشل.
"""

from django.test import TestCase

from retail.models import PosSession, SalesInvoice
from retail.tests import RetailInvoiceTests, invoice_fixtures


class ReturnPriceAndPosAtomicTests(TestCase):
    # نفس تهيئة ومساعدات اختبارات فواتير التجزئة، بلا إعادة تشغيل اختباراتها.
    @classmethod
    def setUpTestData(cls):
        invoice_fixtures(cls)

    setUp = RetailInvoiceTests.setUp
    _create_invoice = RetailInvoiceTests._create_invoice
    _post_approved = RetailInvoiceTests._post_approved
    _stock = RetailInvoiceTests._stock

    def test_return_price_above_invoice_price_is_refused(self):
        resp = self._create_invoice(quantity="2")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self._post_approved(invoice_id)
        line = SalesInvoice.objects.get(pk=invoice_id).lines.first()
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice_id,
                "return_date": self.today,
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": line.pk,
                        "quantity": "1",
                        "unit_price": "1000",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_failed_pos_sale_leaves_no_draft_invoice(self):
        PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=self.cash)
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": [{"product": self.product.pk, "quantity": 99}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(
            SalesInvoice.objects.filter(company=self.company).exists(),
            "بيع فاشل لا يترك فاتورة محفوظة",
        )
