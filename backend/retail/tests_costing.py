"""اختبارات محرك التكلفة — FIFO مقابل المتوسط المتحرك مقابل المعيارية.

نفس الاستلامات، ثلاث نتائج مختلفة لتكلفة البضاعة المباعة — هذا جوهر الجرد المستمر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product, Stock
from retail.tests import make_company


def _receive(company, branch, product, qty, cost, src="test"):
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        source_type=src,
        source_id=f"{product.sku}-{qty}-{cost}",
    )


class CostingMethodTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.products = {}
        for method in ("FIFO", "AVG", "STD"):
            product = Product.objects.create(
                company=cls.company,
                name=f"صنف {method}",
                sku=f"P-{method}",
                purchase_price=Decimal("50"),
                sale_price=Decimal("100"),
                cost_method=method,
                standard_cost=Decimal("55"),
            )
            cls.products[method] = product

    def _stock_two_receipts(self, method):
        """استلام 10 @ 50 ثم 10 @ 70 لنفس المنتج."""
        product = self.products[method]
        _receive(self.company, self.branch, product, 10, 50)
        _receive(self.company, self.branch, product, 10, 70)
        return product

    def test_fifo_cogs_uses_oldest_layer(self):
        product = self._stock_two_receipts("FIFO")
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            source_type="test",
            source_id="fifo-sell",
        )
        # أقدم طبقة أولًا: 10 × 50
        self.assertEqual(cogs, Decimal("500.00"))

    def test_average_cogs_uses_weighted_average(self):
        product = self._stock_two_receipts("AVG")
        stock = Stock.objects.get(branch=self.branch, product=product)
        # (10×50 + 10×70) / 20 = 60
        self.assertEqual(stock.average_cost, Decimal("60.0000"))
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            source_type="test",
            source_id="avg-sell",
        )
        self.assertEqual(cogs, Decimal("600.00"))

    def test_standard_cogs_uses_standard_cost(self):
        product = self._stock_two_receipts("STD")
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            source_type="test",
            source_id="std-sell",
        )
        # 10 × 55 (المعيارية) — لا علاقة بسعر الشراء الفعلي
        self.assertEqual(cogs, Decimal("550.00"))

    def test_same_receipts_different_cogs_by_method(self):
        """الاختبار الحاسم: نفس الاستلامات → COGS مختلفة لكل طريقة."""
        results = {}
        for method in ("FIFO", "AVG", "STD"):
            product = self._stock_two_receipts(method)
            results[method] = consume_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("10"),
                source_type="test",
                source_id=f"{method}-sell",
            )
        self.assertEqual(results["FIFO"], Decimal("500.00"))
        self.assertEqual(results["AVG"], Decimal("600.00"))
        self.assertEqual(results["STD"], Decimal("550.00"))
        self.assertNotEqual(results["FIFO"], results["AVG"])
        self.assertNotEqual(results["AVG"], results["STD"])

    def test_standard_variance_on_receipt(self):
        product = self.products["STD"]
        result = _receive(self.company, self.branch, product, 10, 70)
        # (70 − 55) × 10 = +150 فرق يُرحَّل مدينًا على 5100
        self.assertEqual(result["variance"], Decimal("150.00"))
        self.assertEqual(result["inventory_value"], Decimal("550.00"))
        result2 = _receive(self.company, self.branch, product, 10, 50)
        # (50 − 55) × 10 = −50
        self.assertEqual(result2["variance"], Decimal("-50.00"))

    def test_average_recalculated_on_every_receipt(self):
        product = self.products["AVG"]
        _receive(self.company, self.branch, product, 10, 50)
        stock = Stock.objects.get(branch=self.branch, product=product)
        self.assertEqual(stock.average_cost, Decimal("50.0000"))
        _receive(self.company, self.branch, product, 10, 70)
        stock.refresh_from_db()
        self.assertEqual(stock.average_cost, Decimal("60.0000"))
        _receive(self.company, self.branch, product, 20, 80)
        stock.refresh_from_db()
        # (20×60 + 20×80) / 40 = 70
        self.assertEqual(stock.average_cost, Decimal("70.0000"))

    def test_fifo_layers_tracked_per_receipt(self):
        from retail.models import StockCostLayer

        product = self._stock_two_receipts("FIFO")
        layers = list(StockCostLayer.objects.filter(branch=self.branch, product=product).order_by("created_at"))
        self.assertEqual(len(layers), 2)
        self.assertEqual(layers[0].unit_cost, Decimal("50.0000"))
        self.assertEqual(layers[1].unit_cost, Decimal("70.0000"))
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("15"),
            source_type="test",
            source_id="fifo-15",
        )
        layers = list(StockCostLayer.objects.filter(branch=self.branch, product=product).order_by("created_at"))
        self.assertEqual(layers[0].quantity, Decimal("0"))
        self.assertEqual(layers[1].quantity, Decimal("5"))

    def test_stock_value_by_method(self):
        fifo = self._stock_two_receipts("FIFO")
        avg = self._stock_two_receipts("AVG")
        std = self._stock_two_receipts("STD")
        # FIFO: 10×50 + 10×70 = 1200 — AVG: 20×60 = 1200 — STD: 20×55 = 1100
        self.assertEqual(stock_value(self.company, self.branch, fifo), Decimal("1200.00"))
        self.assertEqual(stock_value(self.company, self.branch, avg), Decimal("1200.00"))
        self.assertEqual(stock_value(self.company, self.branch, std), Decimal("1100.00"))

    def test_consume_more_than_stock_refused(self):
        product = self._stock_two_receipts("FIFO")
        with self.assertRaises(ValueError):
            consume_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("25"),
                source_type="test",
                source_id="over",
            )
        stock = Stock.objects.get(branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("20"))

    def test_company_default_method_used_when_product_has_none(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف افتراضي",
            sku="P-DEF",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=None,
        )
        self.company.default_cost_method = "AVG"
        self.company.save(update_fields=["default_cost_method"])
        _receive(self.company, self.branch, product, 10, 50)
        _receive(self.company, self.branch, product, 10, 70)
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            source_type="test",
            source_id="def-sell",
        )
        self.assertEqual(cogs, Decimal("600.00"))


class CostingJournalTests(TestCase):
    """فروقات المعيارية تظهر في قيد فاتورة الشراء (5100)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine

        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد اختبار", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف معياري",
            sku="P-STD-J",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="STD",
            standard_cost=Decimal("55"),
        )
        cls.today = str(datetime.date.today())
        cls.invoice = PurchaseInvoice.objects.create(
            company=cls.company, branch=cls.branch, supplier=cls.supplier, number="PI-TEST", invoice_date=cls.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("70"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.invoice.refresh_from_db()

    def test_std_variance_posted_to_5100(self):
        from purchasing.services import post_purchase_invoice

        post_purchase_invoice(self.invoice, user=self.user)
        entry = JournalEntry.objects.get(pk=self.invoice.journal_entry_id)
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        # مخزون بالقيمة المعيارية 550 + فرق 150 على 5100 + دائن مورّد 700
        self.assertEqual(lines["1200"][0], Decimal("550.00"))
        self.assertEqual(lines["5100"][0], Decimal("150.00"))
        self.assertEqual(lines["2000"][1], Decimal("700.00"))


class StockValueLegacyTests(CostingMethodTests):
    def test_fifo_mixed_layered_and_legacy_stock_vs_gl_1200(self):
        """100 وحدة: 60 مطبَّقة بـ 6,000 + 40 قديمة بلا طبقات بـ 80
        → القيمة الصحيحة 9,200 وتطابق رصيد حساب المخزون 1200."""
        from accounting.services import get_account, post_journal

        product = self.products["FIFO"]
        product.purchase_price = Decimal("80")
        product.save(update_fields=["purchase_price"])
        _receive(self.company, self.branch, product, 60, 100)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        Stock.objects.filter(pk=stock.pk).update(quantity=Decimal("100"))  # 40 وحدة قديمة بلا طبقات
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("9200.00"))
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="رصيد افتتاحي مخزون",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("9200"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("9200")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        from accounting.models import JournalLine
        from django.db.models import Sum

        gl_1200 = JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, "1200")
        ).aggregate(net=Sum("debit") - Sum("credit"))["net"] or Decimal("0")
        self.assertEqual(gl_1200, stock_value(self.company, self.branch, product))

    def test_fifo_all_legacy_stock_valued_at_purchase_price(self):
        product = self.products["FIFO"]
        product.purchase_price = Decimal("80")
        product.save(update_fields=["purchase_price"])
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("40"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("3200.00"))
