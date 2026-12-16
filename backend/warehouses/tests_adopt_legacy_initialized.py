"""دمج رصيد قديم بلا مخزن: علامة «المتوسط مهيأ» تنتقل (صفر مهيأ ليس غير مهيأ)."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.services import create_fiscal_year
from reports.tests_stock_ledger import make_company
from retail.costing import _avg_unit_cost
from retail.models import Product, Stock
from warehouses.models import Warehouse
from warehouses.services import set_default_warehouse


class AdoptLegacyAverageInitializedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, timezone.localdate().year)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مخفَّض",
            sku="NRV-ZERO",
            purchase_price=Decimal("100"),
            cost_method="AVG",
        )

    def test_merge_carries_initialized_flag_when_average_is_zero(self):
        # رصيد قديم بلا مخزن: 10 وحدات بمتوسط صفر مهيأ (خُفّض إلى الصفر).
        legacy = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=None,
            product=self.product,
            quantity=Decimal("10"),
            average_cost=Decimal("0"),
            average_cost_initialized=True,
        )
        self.assertEqual(legacy.average_cost, Decimal("0"))

        # رصيد في المخزن الافتراضي: صفر وعلامة غير مهيأة.
        warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-ADOPT",
            name="مخزن التبني",
            is_default=False,
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse,
            product=self.product,
            quantity=Decimal("0"),
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )

        set_default_warehouse(warehouse)

        merged = Stock.objects.get(company=self.company, branch=self.branch, warehouse=warehouse, product=self.product)
        self.assertEqual(merged.quantity, Decimal("10"))
        self.assertEqual(merged.average_cost, Decimal("0"))
        self.assertTrue(merged.average_cost_initialized)
        # التكلفة صفر لا سعر الشراء (100).
        self.assertEqual(_avg_unit_cost(merged, self.product), Decimal("0"))
        self.assertFalse(
            Stock.objects.filter(company=self.company, branch=self.branch, warehouse__isnull=True).exists()
        )

    def test_merge_keeps_flag_false_when_neither_side_initialized(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=None,
            product=self.product,
            quantity=Decimal("3"),
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )
        warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-ADOPT2",
            name="مخزن التبني 2",
            is_default=False,
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse,
            product=self.product,
            quantity=Decimal("0"),
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )

        set_default_warehouse(warehouse)

        merged = Stock.objects.get(company=self.company, branch=self.branch, warehouse=warehouse, product=self.product)
        self.assertEqual(merged.quantity, Decimal("3"))
        self.assertFalse(merged.average_cost_initialized)
