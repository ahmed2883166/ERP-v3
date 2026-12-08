"""تسوية مخزون بموقع تخزين: النطاق هو المخزن، والموقع وسم على الحركة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch
from core.services import create_company_with_setup
from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockMovement
from retail.services import post_stock_adjustment
from retail.tests import make_company
from warehouses.models import StorageLocation, Warehouse


class StockAdjustmentLocationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.warehouse_a = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="A",
            name="مخزن أ",
            is_default=True,
        )
        self.warehouse_b = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="B",
            name="مخزن ب",
        )
        self.location_a = StorageLocation.objects.create(
            company=self.company,
            warehouse=self.warehouse_a,
            code="A-S1",
            name="رف أ",
        )
        self.location_b = StorageLocation.objects.create(
            company=self.company,
            warehouse=self.warehouse_b,
            code="B-S1",
            name="رف ب",
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف موقع",
            sku="LOC-ADJ",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        # إجمالي الفرع 5، لكن الافتراضي أ فيه 2 وب فيه 3.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="loc-adj-a",
            warehouse=self.warehouse_a,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="loc-adj-b",
            warehouse=self.warehouse_b,
        )
        self._adjustment_seq = 0

    def _adjustment(self, system_quantity, counted_quantity):
        self._adjustment_seq += 1
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"ADJ-LOC-{self._adjustment_seq}",
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal(str(system_quantity)),
            counted_quantity=Decimal(str(counted_quantity)),
        )
        return adjustment

    def _quantity(self, warehouse):
        return Stock.objects.get(branch=self.branch, warehouse=warehouse, product=self.product).quantity

    def test_location_requires_explicit_warehouse(self):
        adjustment = self._adjustment(5, 2)

        with self.assertRaisesMessage(ValueError, "حدّد المخزن صراحةً"):
            post_stock_adjustment(adjustment, created_by=self.user, location=self.location_b)

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.DRAFT)
        self.assertEqual(self._quantity(self.warehouse_a), Decimal("2"))
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("3"))

    def test_two_warehouses_location_adjustment_uses_its_warehouse_balance(self):
        # العجز 3 يساوي رصيد ب وحده، رغم أن الافتراضي أ فيه 2 فقط.
        adjustment = self._adjustment(3, 0)

        post_stock_adjustment(
            adjustment,
            created_by=self.user,
            warehouse=self.warehouse_b,
            location=self.location_b,
        )

        self.assertEqual(self._quantity(self.warehouse_a), Decimal("2"))
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("0"))
        movement = StockMovement.objects.get(
            source_type="stock_adjustment",
            source_id=adjustment.number,
            kind=StockMovement.Kind.ADJUSTMENT_LOSS,
        )
        self.assertEqual(movement.warehouse_id, self.warehouse_b.pk)
        self.assertEqual(movement.location_id, self.location_b.pk)
        self.assertEqual(movement.quantity, Decimal("-3"))

    def test_branch_total_is_not_compared_when_warehouse_and_location_are_named(self):
        # 5 إجمالي الفرع، لا رصيد أ (2)؛ فلا تُقبل التسوية على أ/موقعه.
        adjustment = self._adjustment(5, 2)

        with self.assertRaisesMessage(ValueError, "تغيّر الرصيد الدفتري"):
            post_stock_adjustment(
                adjustment,
                created_by=self.user,
                warehouse=self.warehouse_a,
                location=self.location_a,
            )

        self.assertEqual(self._quantity(self.warehouse_a), Decimal("2"))
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("3"))

    def test_shortage_exceeding_named_warehouse_balance_is_refused(self):
        adjustment = self._adjustment(2, -1)

        with self.assertRaisesMessage(ValueError, "يتجاوز رصيد المخزن A"):
            post_stock_adjustment(
                adjustment,
                created_by=self.user,
                warehouse=self.warehouse_a,
                location=self.location_a,
            )

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.DRAFT)
        self.assertEqual(self._quantity(self.warehouse_a), Decimal("2"))
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("3"))

    def test_location_must_belong_to_named_warehouse_branch_and_company(self):
        adjustment = self._adjustment(2, 1)
        with self.assertRaisesMessage(ValueError, "لا ينتمي إلى المخزن"):
            post_stock_adjustment(
                adjustment,
                created_by=self.user,
                warehouse=self.warehouse_a,
                location=self.location_b,
            )

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر", is_main=False)
        other_branch_warehouse = Warehouse.objects.create(
            company=self.company,
            branch=other_branch,
            code="C",
            name="مخزن فرع آخر",
        )
        other_branch_location = StorageLocation.objects.create(
            company=self.company,
            warehouse=other_branch_warehouse,
            code="C-S1",
            name="رف فرع آخر",
        )
        with self.assertRaisesMessage(ValueError, "المخزن غير موجود"):
            post_stock_adjustment(
                adjustment,
                created_by=self.user,
                warehouse=other_branch_warehouse,
                location=other_branch_location,
            )

        other_company = create_company_with_setup(name="شركة أخرى")
        other_company_branch = other_company.branches.filter(is_main=True).first()
        other_company_warehouse = Warehouse.objects.create(
            company=other_company,
            branch=other_company_branch,
            code="A",
            name="مخزن شركة أخرى",
        )
        other_company_location = StorageLocation.objects.create(
            company=other_company,
            warehouse=other_company_warehouse,
            code="A-S1",
            name="رف شركة أخرى",
        )
        with self.assertRaisesMessage(ValueError, "موقع التخزين غير موجود"):
            post_stock_adjustment(
                adjustment,
                created_by=self.user,
                warehouse=self.warehouse_a,
                location=other_company_location,
            )

        self.assertEqual(self._quantity(self.warehouse_a), Decimal("2"))
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("3"))

    def test_api_location_without_warehouse_or_unknown_location_is_400(self):
        adjustment = self._adjustment(3, 0)
        url = f"/api/retail/adjustments/{adjustment.pk}/post/"

        response = self.client.post(url, {"location": self.location_b.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

        response = self.client.post(
            url,
            {"warehouse": self.warehouse_b.pk, "location": 999999},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.DRAFT)
        self.assertEqual(self._quantity(self.warehouse_b), Decimal("3"))
