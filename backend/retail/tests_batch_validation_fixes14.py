"""fixes14: تحقق التشغيلة المحددة — منتج/فرع/شركة/كفاية الرصيد."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch, Company
from retail.models import Product, ProductBatch
from retail.tests import make_company
from retail.tracking import consume_batch, consume_batch_fifo, validate_batch_for_sale


class BatchValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, _user = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.other_company = Company.objects.create(name="شركة أخرى", currency=cls.company.currency)
        cls.other_company_branch = Branch.objects.create(company=cls.other_company, name="فرع الشركة الأخرى")
        cls.product = cls._product(cls, cls.company, "صنف تشغيلة", "BV1")
        cls.other_product = cls._product(cls, cls.company, "صنف آخر", "BV2")
        cls.expiry = datetime.date.today() + datetime.timedelta(days=90)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_branch.refresh_from_db()
        self.other_company.refresh_from_db()
        self.other_company_branch.refresh_from_db()

    def _product(self, company, name, sku):
        return Product.objects.create(
            company=company,
            name=name,
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _batch(self, *, company=None, branch=None, product=None, number="B1", quantity="10"):
        return ProductBatch.objects.create(
            company=company or self.company,
            branch=branch or self.branch,
            product=product or self.product,
            batch_number=number,
            expiry_date=self.expiry,
            quantity=Decimal(quantity),
        )

    def _consume(self, batch, quantity="3"):
        return consume_batch(
            batch,
            Decimal(quantity),
            product=self.product,
            branch=self.branch,
            company=self.company,
        )

    def test_same_product_and_branch_accepted(self):
        batch = self._batch(quantity="10")
        validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("7"))

    def test_different_product_refused_balance_unchanged(self):
        batch = self._batch(product=self.other_product, quantity="10")
        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        with self.assertRaises(ValueError):
            self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("10"))

    def test_other_branch_refused_balance_unchanged(self):
        batch = self._batch(branch=self.other_branch, quantity="10")
        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        with self.assertRaises(ValueError):
            self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("10"))

    def test_other_company_refused_balance_unchanged(self):
        # تشغيلة شركة أخرى (منتجها وفرعها منها) على مستند شركتنا.
        foreign_product = self._product(self.other_company, "صنف أجنبي", "BV3")
        batch = self._batch(
            company=self.other_company,
            branch=self.other_company_branch,
            product=foreign_product,
            quantity="10",
        )
        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        with self.assertRaises(ValueError):
            self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("10"))

    def test_company_mismatch_alone_refused(self):
        # نفس المنتج والفرع لكن شركة التشغيلة مختلفة (بيانات غير متسقة).
        batch = self._batch(company=self.other_company, quantity="10")
        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        with self.assertRaises(ValueError):
            self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("10"))

    def test_insufficient_balance_refused_no_change(self):
        batch = self._batch(quantity="2")
        with self.assertRaises(ValueError):
            validate_batch_for_sale(batch, product=self.product, branch=self.branch, quantity=Decimal("3"))
        with self.assertRaises(ValueError):
            self._consume(batch, "3")
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("2"))

    def test_fifo_insufficient_refused_no_partial_deduction(self):
        first = self._batch(number="B1", quantity="2")
        second = self._batch(number="B2", quantity="2")
        with self.assertRaises(ValueError):
            consume_batch_fifo(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("5"),
            )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.quantity, Decimal("2"))
        self.assertEqual(second.quantity, Decimal("2"))


class BatchShortageCostTests(TestCase):
    """STOCK-ADJ-NEW-02: عجز تشغيلة محددة بتكلفة وحدتها، لا أقدم طبقة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def _setup(self, method, sku):
        from retail.costing import receive_stock
        from retail.tracking import receive_batch

        product = Product.objects.create(
            company=self.company,
            name=f"صنف {method}",
            sku=sku,
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method=method,
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        # طبقة/رصيد أقدم بتكلفة 10، ثم تشغيلة بتكلفة وحدة 20.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("20"),
        )
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="B20",
            expiry_date=None,
            quantity=Decimal("10"),
            unit_cost=Decimal("20"),
        )
        return product, batch

    def _shortage(self, product, batch, number):
        from retail.models import StockAdjustment, StockAdjustmentLine
        from retail.services import post_stock_adjustment

        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            number=number,
            adjustment_date=datetime.date.today(),
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product,
            batch=batch,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )
        return post_stock_adjustment(adjustment, created_by=self.user)

    def _assert_loss_40_value_260(self, adjustment, product, batch):
        from retail.costing import stock_value
        from retail.models import Stock

        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("8"))
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("18"))
        # القيمة قبل: 10×10 + 10×20 = 300؛ بعد عجز 2×20: 260.
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("260.00"))
        lines = {line.account.code: line for line in adjustment.journal_entry.lines.all()}
        self.assertEqual(lines["5200"].debit, Decimal("40.00"))
        self.assertEqual(lines["1200"].credit, Decimal("40.00"))
        line = adjustment.lines.get()
        self.assertEqual(line.unit_cost, Decimal("20.0000"))

    def test_fifo_batch_shortage_at_batch_cost_not_oldest_layer(self):
        from retail.models import StockCostLayer

        product, batch = self._setup("FIFO", "ADJ-FIFO")
        adjustment = self._shortage(product, batch, "ADJ-F1")
        self._assert_loss_40_value_260(adjustment, product, batch)
        layers = {
            layer.unit_cost: layer.quantity for layer in StockCostLayer.objects.filter(product=product, quantity__gt=0)
        }
        # الطبقة الأقدم (10) لم تُمسّ؛ النقص من طبقة التشغيلة (20).
        self.assertEqual(layers, {Decimal("10.0000"): Decimal("10"), Decimal("20.0000"): Decimal("8")})

    def test_avg_batch_shortage_at_batch_cost_average_reconciled(self):
        product, batch = self._setup("AVG", "ADJ-AVG")
        adjustment = self._shortage(product, batch, "ADJ-A1")
        self._assert_loss_40_value_260(adjustment, product, batch)
