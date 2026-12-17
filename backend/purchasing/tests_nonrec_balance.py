"""توازن القيد عند رسملة ضريبة غير قابلة للاسترداد بفاتورة استلام.

السيناريو: إذن استلام رحّل المخزون، ثم فاتورة الشراء لا تستلم مخزونًا
(الكمية كلها استُلمت بالإذن) فلا قيمة مخزون على بنود الفاتورة نفسها.
ضريبة غير قابلة للاسترداد تُرسمل على المخزون فيجب أن يبقى لها سطر مدين:
بلا سطر، اختل توازن القيد (مدين 1000 ≠ دائن 1100) وتوقّف ترحيل الفاتورة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import _inventory_entries_lines, post_goods_receipt, post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product
from tax.services import seed_tax_codes


class NonRecoverableTaxWithoutStockLinesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.code_sched = {c.code: c for c in seed_tax_codes(cls.company)}["VAT-5-SCHEDULE"]
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بلا استلام بالفاتورة",
            sku="NONREC-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode="BATCH",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _entry(self, invoice):
        return JournalEntry.objects.get(company=self.company, source_type="purchase_invoice", source_id=str(invoice.pk))

    def test_entry_balances_when_invoice_has_no_inventory_value(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-NONREC",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-NONREC",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            batch_number="NB1",
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-NONREC",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("10"),
            tax_code=self.code_sched,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(invoice, user=self.user)

        entry = self._entry(invoice)
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit, "القيد غير متوازن — سطر ضريبة غير قابلة للاسترداد سقط")
        # الضريبة غير القابلة للاسترداد (100) تُرسمل على حساب المخزون.
        inventory_debit = sum((line.debit for line in entry.lines.all() if line.account.code == "1200"), Decimal("0"))
        self.assertEqual(inventory_debit, Decimal("100.00"))

    def test_helper_keeps_amount_when_there_are_no_stock_entries(self):
        lines = _inventory_entries_lines(self.company, [], Decimal("100"), side="debit")
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["account"].code, "1200")
        self.assertEqual(lines[0]["debit"], Decimal("100"))
        self.assertEqual(lines[0]["credit"], Decimal("0"))
