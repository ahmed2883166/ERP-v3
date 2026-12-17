"""مرتجع شراء صنف AVG يُسحب بمتوسط المخزون لا بتكلفة الاستلام القديمة.

سيناريو أحمد: شراء 10 × 100 = 1000، ثم 100 تكلفة إضافية مرسملة →
المتوسط 110 وقيمة المخزون 1100. مرتجع وحدة واحدة يجب أن يخرج بـ110
(القيمة الدفترية) فيبقى المتوسط 110 وقيمة المخزون 990، والفرق 10 بين
سعر المورد (100) والقيمة الدفترية (110) يمشي على 5100 فرق سعر —
لا يُحمَّل على المخزون ولا على هامش البيع. FIFO لا يتأثر: يسحب تكلفة
الطبقة الفعلية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from retail.costing import receive_stock
from retail.models import Product, Stock


class AveragePurchaseReturnCostTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف متوسط",
            sku="AVG-RET-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice(self, quantity="10", unit_cost="100"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-AVG-RET",
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal(quantity), unit_cost=Decimal(unit_cost)
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _landed_cost(self, invoice, amount="100"):
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number="LC-AVG-1",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="نقل", amount=Decimal(amount))
        post_landed_cost(doc, user=self.user)

    def _stock(self):
        return Stock.objects.get(company=self.company, branch=self.branch, product=self.product, warehouse__isnull=True)

    def _return(self, invoice, line, quantity="1"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-AVG-RET",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            invoice_line=line,
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def test_avg_return_removes_at_current_average_and_keeps_it(self):
        invoice, line = self._invoice()
        self._landed_cost(invoice)
        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("10"))
        self.assertEqual(stock.average_cost, Decimal("110"))

        pr = self._return(invoice, line)

        stock.refresh_from_db()
        # 9 × 110 = 990، والمتوسط كما هو.
        self.assertEqual(stock.quantity, Decimal("9"))
        self.assertEqual(stock.average_cost, Decimal("110"))
        self.assertEqual((stock.quantity * stock.average_cost).quantize(Decimal("0.01")), Decimal("990.00"))

        pr.refresh_from_db()
        entry = pr.journal_entry
        print("ENTRY", [(row.account.code, str(row.debit), str(row.credit)) for row in entry.lines.all()])
        lines = {(line.account.code, "debit" if line.debit else "credit"): line for line in entry.lines.all()}
        # المخزون يخرج بالقيمة الدفترية 110، والفرق 10 على 5100.
        self.assertEqual(lines[("1200", "credit")].credit, Decimal("110.00"))
        self.assertEqual(lines[("5100", "debit")].debit, Decimal("10.00"))
        debit = sum((row.debit for row in entry.lines.all()), Decimal("0"))
        credit = sum((row.credit for row in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)

    def test_fifo_return_still_uses_the_layer_cost(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف FIFO",
            sku="FIFO-RET-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="purchase_invoice_line",
            source_id="FIFO-1",
        )
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-FIFO-RET",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr, product=product, quantity=Decimal("1"), unit_cost=Decimal("100")
        )
        post_purchase_return(pr, user=self.user)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse__isnull=True)
        self.assertEqual(stock.quantity, Decimal("9"))
        pr.refresh_from_db()
        entry = pr.journal_entry
        inventory_credit = sum((row.credit for row in entry.lines.all() if row.account.code == "1200"), Decimal("0"))
        self.assertEqual(inventory_credit, Decimal("100.00"))
