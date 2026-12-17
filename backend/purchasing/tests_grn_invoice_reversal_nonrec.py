"""fixes13-G: عكس فاتورة إذن استلام يعكس رسملة الضريبة غير القابلة.

استلام 10×100 في مخزن B، بيع 6 قبل الفاتورة، فاتورة بضريبة غير
قابلة 100 رُسملت على المتبقي 4 (قيمة المخزون 500 = 1200). عكس
الفاتورة يجب أن يطرح الـ100 المحفوظة من الطبقة/المتوسط فيعود
المخزون 400 ويطابق 1200، ويعود 2020 دائنًا بقيمة الاستلام.
بيع إضافي بعد الرسملة يجعل العكس الدقيق مستحيلًا فيُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, post_journal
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
from purchasing.services import post_goods_receipt, post_purchase_invoice, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.costing import consume_stock, stock_value
from retail.models import Product
from tax.services import seed_tax_codes
from warehouses.models import Warehouse


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((line.debit - line.credit for line in lines), Decimal("0"))


class GrnInvoiceReversalNonRecTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.warehouse_b = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-B", name="مخزن ب", is_default=False
        )
        codes = {c.code: c for c in seed_tax_codes(cls.company)}
        cls.code_sched = codes["VAT-5-SCHEDULE"]  # غير قابلة للاسترداد

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()
        self.warehouse_b.refresh_from_db()

    def _invoice(self, sku, method):
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
        )
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{sku}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.warehouse_b,
            number=f"GRN-{sku}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("6"),
            warehouse=self.warehouse_b,
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تكلفة مبيعات اختبار",
            lines=[
                {"account": get_account(self.company, "5000"), "debit": cogs, "credit": Decimal("0")},
                {"account": get_account(self.company, "1200"), "debit": Decimal("0"), "credit": cogs},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-{sku}",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=inv,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("10"),
            tax_code=self.code_sched,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(inv, user=self.user)
        line.refresh_from_db()
        self.assertEqual(line.nonrec_tax_applied_to_stock, Decimal("100"))
        self.assertEqual(line.nonrec_tax_applied_quantity, Decimal("4"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("500"))
        return product, grn, grl, inv

    def _scenario(self, sku, method):
        gl1200_start = gl(self.company, "1200")
        gl2020_start = gl(self.company, "2020")
        product, grn, grl, inv = self._invoice(sku, method)
        self.assertEqual(gl(self.company, "1200") - gl1200_start, Decimal("500"))
        self.assertEqual(gl(self.company, "2020") - gl2020_start, Decimal("0"))

        reverse_purchase_invoice(inv, user=self.user)

        inv.refresh_from_db()
        grl.refresh_from_db()
        self.assertEqual(inv.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(grl.invoiced_quantity, Decimal("0"))
        # الرسملة عُكست: 4×100 في المخزن وتطابق 1200، و2020 عاد
        # دائنًا بقيمة الاستلام كاملة.
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("400"))
        self.assertEqual(gl(self.company, "1200") - gl1200_start, Decimal("400"))
        self.assertEqual(gl(self.company, "2020") - gl2020_start, Decimal("-1000"))

        # إعادة فوترة الكمية نفسها ترسمل الضريبة من جديد بلا ازدواج.
        inv2 = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-{sku}-2",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=inv.purchase_order,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=inv2,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("10"),
            tax_code=self.code_sched,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(inv2, user=self.user)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("500"))
        self.assertEqual(gl(self.company, "1200") - gl1200_start, Decimal("500"))

    def test_fifo_reversal_restores_stock_and_1200(self):
        self._scenario("NR13-FIFO", "FIFO")

    def test_avg_reversal_restores_stock_and_1200(self):
        self._scenario("NR13-AVG", "AVG")

    def _refusal(self, sku, method):
        product, _grn, _grl, inv = self._invoice(sku, method)
        # بيع وحدة بعد الرسملة: نصيبها من الضريبة دخل تكلفة
        # المبيعات، فعكس الفاتورة كاملة لم يعد دقيقًا.
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("1"),
            warehouse=self.warehouse_b,
        )
        with self.assertRaises(ValueError):
            reverse_purchase_invoice(inv, user=self.user)
        inv.refresh_from_db()
        self.assertEqual(inv.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("375"))

    def test_fifo_reversal_refused_after_later_sale(self):
        self._refusal("NR13-FIFO-X", "FIFO")

    def test_avg_reversal_refused_after_later_sale(self):
        self._refusal("NR13-AVG-X", "AVG")
