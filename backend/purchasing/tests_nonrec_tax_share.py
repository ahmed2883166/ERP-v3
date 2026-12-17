"""fixes12 بندا 5/7: نصيب مرتجع الضريبة غير القابلة المطبَّقة فعليًا
ومخزن إذن الاستلام في تعديل تكلفة المخزون.

سيناريو: استلام 10×100 في مخزن B غير الافتراضي، بيع 6 قبل وصول
الفاتورة، فاتورة بضريبة غير قابلة 100 تُوزَّع على المتبقي 4
(25/وحدة لا 10 الأصلية)، ثم مرتجع 2 ثم 2 — دفتر المخزون في B
يساوي 1200 بعد كل خطوة، والمخزن الافتراضي لا يمسّه التعديل.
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
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from retail.costing import consume_stock, stock_value
from retail.models import Product, Stock
from tax.services import seed_tax_codes
from warehouses.models import Warehouse


def gl1200(company):
    lines = effective_journal_lines(company).filter(account__code="1200")
    return sum((line.debit - line.credit for line in lines), Decimal("0"))


class NonRecTaxShareGrnWarehouseTests(TestCase):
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

    def _scenario(self, sku, method):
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
        gl_start = gl1200(self.company)
        post_goods_receipt(grn, user=self.user)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("1000"))
        # بيع 6 من مخزن B قبل وصول الفاتورة + قيد تكلفة المبيعات.
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("6"),
            warehouse=self.warehouse_b,
        )
        self.assertEqual(cogs, Decimal("600"))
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
        # فاتورة إذن بضريبة غير قابلة 10% = 100 على 10×100.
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
        # المطبَّق فعليًا 100 موزعة على المتبقي 4 في مخزن B.
        self.assertEqual(line.nonrec_tax_applied_to_stock, Decimal("100"))
        self.assertEqual(line.nonrec_tax_applied_quantity, Decimal("4"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("500"))
        self.assertEqual(gl1200(self.company) - gl_start, Decimal("500"))
        # المخزن الافتراضي لم يمسّه تعديل الضريبة.
        default_value = stock_value(self.company, self.branch, product) - Decimal("500")
        self.assertEqual(default_value, Decimal("0"))
        # مرتجع 2: نصيبه من المطبَّق 50 (لا 20 الأصلية) فيُزال 250.
        for number in (f"PR-{sku}-1", f"PR-{sku}-2"):
            pret = PurchaseReturn.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                number=number,
                return_date=self.today,
                purchase_invoice=inv,
            )
            rline = PurchaseReturnLine.objects.create(
                purchase_return=pret,
                product=product,
                invoice_line=line,
                quantity=Decimal("2"),
                unit_cost=Decimal("100"),
                tax_rate=Decimal("10"),
            )
            post_purchase_return(pret, user=self.user)
            rline.refresh_from_db()
            self.assertEqual(rline.removed_cost, Decimal("250"))
            self.assertEqual(
                stock_value(self.company, self.branch, product, warehouse=self.warehouse_b),
                gl1200(self.company) - gl_start,
            )
        # بعد مرتجعَي 2+2: لا مخزون ولا رصيد 1200 متبقٍ من السيناريو.
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.warehouse_b), Decimal("0"))
        self.assertEqual(gl1200(self.company) - gl_start, Decimal("0"))
        stock_b = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse_b, product=product
        )
        self.assertEqual(stock_b.quantity, Decimal("0"))

    def test_fifo_grn_warehouse_and_return_share(self):
        self._scenario("NR12-FIFO", "FIFO")

    def test_avg_grn_warehouse_and_return_share(self):
        self._scenario("NR12-AVG", "AVG")
