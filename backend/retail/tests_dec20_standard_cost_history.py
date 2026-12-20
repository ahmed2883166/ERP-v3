"""التكلفة المعيارية المؤرخة + رصيد قديم بلا طبقات في دفتر الحركة (بند ٢٠٦).

عيبان:

١) التكلفة المعيارية كانت حقلًا واحدًا على الصنف: تقييم تاريخ ماضٍ يقرأ
   سعر اليوم، فتغيير المعيار يعيد تقييم تقارير فترة سابقة بلا قيد ولا
   إشعار. العلاج: فترات مؤرخة (`StandardCostPeriod`) والقراءة بتاريخ
   الحركة/التقرير.

٢) دفتر حركة المخزون كان يقيّم رصيدًا قديمًا بلا طبقات تكلفة بصفر (كمية
   ٠ وقيمة ٠) بينما محرك التكلفة وتقرير المخزون يقيّمونه بسعر الشراء —
   نفس الرصيد برقمين متضادين في تقريرين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from reports.services import stock_ledger, stock_report
from retail.costing import receive_stock, standard_unit_cost
from retail.models import Product, StandardCostPeriod, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class StandardCostHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.d_before = cls.today - datetime.timedelta(days=30)
        cls.d_change = cls.today - datetime.timedelta(days=10)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="STD", name="مخزن المعياري", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف معياري",
            sku="STD-1",
            purchase_price=Decimal("90"),
            sale_price=Decimal("150"),
            standard_cost=Decimal("100"),
            cost_method="STD",
            tax_rate=Decimal("0"),
        )
        # سعر ١٠٠ حتى يوم التغيير، ثم ١٣٠.
        StandardCostPeriod.objects.create(
            company=cls.company,
            product=cls.product,
            unit_cost=Decimal("100"),
            effective_from=cls.d_before,
            effective_to=cls.d_change - datetime.timedelta(days=1),
        )
        StandardCostPeriod.objects.create(
            company=cls.company,
            product=cls.product,
            unit_cost=Decimal("130"),
            effective_from=cls.d_change,
        )

    def test_standard_unit_cost_reads_the_period_of_the_date(self):
        self.assertEqual(standard_unit_cost(self.product, self.d_before), Decimal("100"))
        self.assertEqual(standard_unit_cost(self.product, self.d_change), Decimal("130"))
        # بلا تاريخ: أحدث فترة (سعر اليوم).
        self.assertEqual(standard_unit_cost(self.product), Decimal("130"))

    def test_product_without_periods_falls_back_to_its_field(self):
        plain = Product.objects.create(
            company=self.company,
            name="صنف بلا فترات",
            sku="STD-2",
            purchase_price=Decimal("70"),
            standard_cost=Decimal("80"),
            cost_method="STD",
            tax_rate=Decimal("0"),
        )
        self.assertEqual(standard_unit_cost(plain, self.d_before), Decimal("80"))

    def test_receipt_variance_uses_standard_cost_of_the_document_date(self):
        # استلام بتاريخ سابق لتغيير المعيار: الفرق على ١٠٠ لا على ١٣٠.
        result = receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("120"),
            warehouse=self.warehouse,
            movement_date=self.d_before,
        )
        self.assertEqual(result["variance"], Decimal("200.00"))  # (١٢٠ − ١٠٠) × ١٠

    def test_ledger_valuation_at_past_date_keeps_the_old_standard_cost(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            movement_date=self.d_before,
        )
        # تغيير المعيار بعد ذلك لا يعيد تقييم تاريخ سابق.
        Product.objects.filter(pk=self.product.pk).update(standard_cost=Decimal("130"))

        past = stock_ledger(self.company, date_to=self.d_before, page_size=None)
        self.assertEqual(past["valuation"][0]["quantity"], "10.000")
        self.assertEqual(past["valuation"][0]["cost_value"], "1000.00")

        today = stock_ledger(self.company, page_size=None)
        self.assertEqual(today["valuation"][0]["cost_value"], "1300.00")


class LegacyStockWithoutLayersTests(TestCase):
    """رصيد قديم بلا طبقات: الدفتر يقرأ قيمته صفر بينما تقرير المخزون ٥٠٠."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="LEG", name="مخزن قديم", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف قديم",
            sku="LEG-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        # رصيد أُنشئ قبل تعدد المخازن/الطبقات: صف مخزون بلا أي طبقة ولا حركة.
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.warehouse,
            product=cls.product,
            quantity=Decimal("10"),
            average_cost=Decimal("50"),
            average_cost_initialized=True,
        )

    def test_ledger_values_legacy_stock_at_purchase_price_like_the_report(self):
        report = stock_report(self.company, self.branch.pk)
        self.assertEqual(Decimal(report["total_value"]), Decimal("500"))

        ledger = stock_ledger(self.company, date_to=self.today, page_size=None)
        row = ledger["valuation"][0]
        self.assertEqual(row["quantity"], "10.000")
        self.assertEqual(row["cost_value"], "500.00")

    def test_ledger_valuation_matches_report_at_past_date_too(self):
        past = stock_ledger(self.company, date_to=self.today - datetime.timedelta(days=1), page_size=None)
        self.assertEqual(past["valuation"][0]["quantity"], "10.000")
        self.assertEqual(past["valuation"][0]["cost_value"], "500.00")
