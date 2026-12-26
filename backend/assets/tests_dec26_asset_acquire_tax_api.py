"""بند ٧ العالي (تقرير المراجعة العميقة ٢٦ ديسمبر): ضريبة الأصل من شاشة/API.

الخدمة `acquire_asset_via_invoice` تفصل الضريبة عند تمرير `tax_rate`، لكن
`AssetAcquireInvoiceSerializer` كان بلا الحقل والview لا يمرره، فأي إرسال
لـ`tax_rate` من الشاشة أو من API يُرفض 400 «حقل غير معروف»، وبدونه يُرسمل
إجمالي الفاتورة في تكلفة الأصل وتضيع ضريبة المدخلات من 2100 ومن الإقرار
(والاهلاك على أساس مضخَّم).

الإصلاح: الحقل في الـserializer، وتمريره للخدمة في الview، وحقل ضريبة في
شاشة الاقتناء. الاختبارات هنا تثبت المسار الكامل من الطلب حتى القيد.
"""

from decimal import Decimal

from assets.tests import ACQUISITION_DATE, AssetsTestBase, gl_balance
from purchasing.models import PurchaseInvoice


class AssetAcquireInvoiceTaxAPITests(AssetsTestBase):
    def _acquire(self, asset_id, amount="11400", **extra):
        body = {
            "supplier": self.supplier.id,
            "amount": amount,
            "invoice_date": str(ACQUISITION_DATE),
        }
        body.update(extra)
        return self.client.post(
            f"/api/assets/assets/{asset_id}/acquire_invoice/?company={self.company.id}",
            body,
            format="json",
        )

    def test_tax_rate_from_the_api_is_split_out_of_the_asset_cost(self):
        """فاتورة 11,400 شامل 14%: تكلفة 10,000 ومدخلات 1,400 ومورد 11,400."""
        data = self._create_asset(cost="11400")
        resp = self._acquire(data["id"], tax_rate="14")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.subtotal, Decimal("10000.00"))
        self.assertEqual(invoice.tax_total, Decimal("1400.00"))
        self.assertEqual(invoice.total, Decimal("11400.00"))
        # التكلفة المسجلة على الأصل هي الصافي، لا الإجمالي.
        asset = self._asset(data["id"])
        self.assertEqual(asset.original_cost, Decimal("10000.00"))
        # القيد: مدين الأصل 10,000 · مدين 2100 1,400 · دائن المورد 11,400.
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("1400.00"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-11400.00"))

    def test_zero_rate_keeps_the_invoice_untaxed(self):
        data = self._create_asset(cost="12000")
        resp = self._acquire(data["id"], amount="12000", tax_rate="0")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.tax_total, Decimal("0.00"))
        self.assertEqual(invoice.subtotal, Decimal("12000.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("12000.00"))

    def test_omitting_the_rate_keeps_the_old_behaviour(self):
        data = self._create_asset(cost="12000")
        resp = self._acquire(data["id"], amount="12000")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.tax_total, Decimal("0.00"))
        self.assertEqual(self._asset(data["id"]).original_cost, Decimal("12000.00"))

    def test_rate_above_100_is_a_field_error(self):
        data = self._create_asset(cost="11400")
        resp = self._acquire(data["id"], tax_rate="140")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.data)
        self.assertFalse(PurchaseInvoice.objects.filter(asset_id=data["id"]).exists())

    def test_negative_rate_is_a_field_error(self):
        data = self._create_asset(cost="11400")
        resp = self._acquire(data["id"], tax_rate="-5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.data)
