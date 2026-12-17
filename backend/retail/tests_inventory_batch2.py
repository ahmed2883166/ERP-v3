"""دفعة المخزون الثانية (ديسمبر ٢٠٢٦): قيد Stock الفريد الجزئي، تبنّي
المخزون القديم بأثر، وفحص الفترة قبل كتابة رصيد افتتاحي.

- `Stock` صف واحد لكل (فرع، مخزن، منتج)، وصف واحد لكل (فرع، منتج) بلا
  مخزن — قيدان جزئيان لأن Postgres يعتبر كل NULL مختلفًا.
- `_adopt_legacy_stock` لم يعد يعدّل كمية أو يحذف صفًا بلا حركة مخزون
  وحدث تدقيق.
- `create_opening_stock` يفحص الفترة (مقفولة / إقرار مقدَّم) قبل كتابة
  حركة المخزون حتى لو كانت القيمة صفرًا.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from audit.models import AuditLog
from core.services import create_fiscal_year
from retail.costing import _get_stock
from retail.models import Product, Stock, StockMovement
from retail.services import create_opening_stock
from retail.tests import make_company
from warehouses.models import Warehouse
from warehouses.services import ensure_default_warehouse, set_default_warehouse


def _product(company, sku):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
    )


class StockUniqueConstraintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="UNQ", name="مخزن القيد", is_default=True
        )
        cls.product = _product(cls.company, "UNQ-1")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.warehouse.refresh_from_db()

    def test_one_row_per_branch_product_without_warehouse(self):
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Stock.objects.create(
                    company=self.company, branch=self.branch, product=self.product, quantity=Decimal("7")
                )
        self.assertEqual(
            Stock.objects.filter(branch=self.branch, product=self.product, warehouse__isnull=True).count(), 1
        )

    def test_one_row_per_branch_warehouse_product(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal("5"),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Stock.objects.create(
                    company=self.company,
                    branch=self.branch,
                    warehouse=self.warehouse,
                    product=self.product,
                    quantity=Decimal("7"),
                )

    def test_get_stock_reuses_the_existing_row(self):
        first = _get_stock(self.company, self.branch, self.product, warehouse=None)
        second = _get_stock(self.company, self.branch, self.product, warehouse=None)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            Stock.objects.filter(branch=self.branch, product=self.product, warehouse__isnull=True).count(), 1
        )


class LegacyStockAdoptionAuditTests(TestCase):
    """تبنّي رصيد قديم بلا مخزن: حركتا خروج/دخول + حدث تدقيق."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _product(cls.company, "LEG-1")

    def _legacy_row(self, quantity):
        return Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=None,
            product=self.product,
            quantity=Decimal(quantity),
            average_cost=Decimal("50"),
        )

    def test_adopt_into_empty_default_logs_movement_and_audit(self):
        legacy = self._legacy_row("4")
        warehouse = ensure_default_warehouse(self.company, self.branch)
        legacy.refresh_from_db()
        self.assertEqual(legacy.warehouse_id, warehouse.pk)
        self.assertEqual(legacy.quantity, Decimal("4"))
        movements = StockMovement.objects.filter(source_type="legacy_adoption", source_id=f"legacy-stock-{legacy.pk}")
        self.assertEqual(movements.count(), 1)
        movement = movements.get()
        self.assertEqual(movement.kind, StockMovement.Kind.TRANSFER_IN)
        self.assertEqual(movement.warehouse_id, warehouse.pk)
        self.assertEqual(movement.quantity, Decimal("4"))
        # لا حركة بمخزن فارغ: قاعدة إعادة نسبة الحركات القديمة للمخزن الافتراضي.
        self.assertFalse(StockMovement.objects.filter(product=self.product, warehouse__isnull=True).exists())
        log = AuditLog.objects.get(resource_type="stock", object_id=legacy.pk, action="update")
        self.assertEqual(log.details["action"], "adopt")
        self.assertEqual(log.branch_id, self.branch.pk)
        self.assertEqual(Decimal(log.details["quantity"]), Decimal("4"))

    def test_merge_into_existing_row_is_logged(self):
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="MRG", name="مخزن الدمج", is_default=True
        )
        target = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse,
            product=self.product,
            quantity=Decimal("6"),
            average_cost=Decimal("40"),
        )
        legacy = self._legacy_row("4")
        # set_default_warehouse هي المسار الذي يتبنّى الأرصدة القديمة.
        set_default_warehouse(warehouse)
        target.refresh_from_db()
        self.assertEqual(target.quantity, Decimal("10"))
        # متوسط مرجح: (٦×٤٠ + ٤×٥٠) ÷ ١٠ = ٤٤
        self.assertEqual(target.average_cost, Decimal("44.0000"))
        self.assertFalse(Stock.objects.filter(pk=legacy.pk).exists())
        log = AuditLog.objects.get(resource_type="stock", object_id=target.pk, action="update")
        self.assertEqual(log.details["action"], "merge")
        self.assertEqual(log.details["merged_ids"], [legacy.pk])
        self.assertEqual(Decimal(log.details["moved_quantity"]), Decimal("4"))
        self.assertEqual(Decimal(log.details["quantity_after"]), Decimal("10"))
        self.assertEqual(
            StockMovement.objects.filter(source_type="legacy_adoption", source_id=f"legacy-stock-{legacy.pk}").count(),
            1,
        )


class OpeningStockPeriodCheckTests(TestCase):
    """رصيد افتتاحي بتاريخ فترة مقفولة يُرفض قبل أي حركة — ولو كانت
    التكلفة صفرًا (القيد لا يُرحّل عندها، فكان الفحص يسقط)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _product(cls.company, "OPEN-1")
        cls.fy = create_fiscal_year(cls.company, 2025)
        cls.fy.periods.filter(name__startswith="مارس").update(is_closed=True)
        cls.closed_date = datetime.date(2025, 3, 15)

    def test_zero_cost_opening_in_closed_period_refused(self):
        with self.assertRaises(ValueError) as ctx:
            create_opening_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("3"),
                unit_cost=Decimal("0"),
                opening_date=self.closed_date,
                created_by=self.user,
            )
        self.assertIn("مقفلة", str(ctx.exception))
        self.assertFalse(StockMovement.objects.filter(source_type="opening_stock").exists())
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.product).exists())

    def test_open_period_zero_cost_opening_still_works(self):
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("0"),
            opening_date=datetime.date(2025, 4, 10),
            created_by=self.user,
        )
        self.assertIsNone(entry.journal_entry_id)
        self.assertTrue(StockMovement.objects.filter(source_type="opening_stock", source_id=str(entry.pk)).exists())
