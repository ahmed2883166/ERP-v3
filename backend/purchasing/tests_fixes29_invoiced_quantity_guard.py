"""fixes29: عكس الفاتورة يُنقص المفوتر من الصف المقفل وبفحص كفاية.

عكس فاتورة مرتبطة بإذن استلام كان يكتب على `line.goods_receipt_line`
(نسخة محمّلة مع الفاتورة) بلا فحص أن المفوتر يكفي — فطرح مزدوج أو
مرتجع مرحّل يترك `invoiced_quantity` سالبًا. الآن البند يُقرأ من
`locked_grls` (الصف المقفل) ويُرفض الطرح إن كان المفوتر أقل من كمية
العكس.
"""

from decimal import Decimal

from purchasing.models import GoodsReceiptLine, PurchaseInvoice
from purchasing.services import post_goods_receipt, post_purchase_invoice, reverse_purchase_invoice
from purchasing.tests_grn_scenarios import GrnScenarioTests


class InvoiceReversalInvoicedQuantityTests(GrnScenarioTests):
    def _posted_invoice(self, qty="4"):
        order = self._order(qty="10")
        grn = post_goods_receipt(self._grn(order, qty), user=self.user)
        invoice = self._invoice(order, grn, qty)
        post_purchase_invoice(invoice, user=self.user)
        return order, grn, PurchaseInvoice.objects.get(pk=invoice.pk)

    def test_reversal_decrements_invoiced_quantity_once(self):
        _, grn, invoice = self._posted_invoice()
        line = GoodsReceiptLine.objects.get(pk=grn.lines.get().pk)
        self.assertEqual(line.invoiced_quantity, Decimal("4"))

        reverse_purchase_invoice(invoice, user=self.user)

        line.refresh_from_db()
        self.assertEqual(line.invoiced_quantity, Decimal("0"))

    def test_double_reversal_does_not_push_invoiced_quantity_negative(self):
        _, grn, invoice = self._posted_invoice()
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)

        with self.assertRaises(ValueError):
            reverse_purchase_invoice(invoice, user=self.user)

        line = GoodsReceiptLine.objects.get(pk=grn.lines.get().pk)
        self.assertEqual(line.invoiced_quantity, Decimal("0"))

    def test_reversal_refused_when_invoiced_quantity_short(self):
        _, grn, invoice = self._posted_invoice()
        grl_id = grn.lines.get().pk
        # مرتجع مرحّل (أو ضبط يدوي) أزال نصيب البند من المفوتر.
        GoodsReceiptLine.objects.filter(pk=grl_id).update(invoiced_quantity=Decimal("0"))

        with self.assertRaises(ValueError):
            reverse_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        line = GoodsReceiptLine.objects.get(pk=grl_id)
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(line.invoiced_quantity, Decimal("0"))
