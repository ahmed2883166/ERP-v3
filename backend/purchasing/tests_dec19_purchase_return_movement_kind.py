"""هجرة إعادة تصنيف حركات المرتجع المستقل (SALE ← PURCHASE_RETURN).

المرتجع المستقل كان يُصرف بنوع SALE الافتراضي، فظهر بيعًا في دفتر الحركة.
الهجرة تعيد تصنيف ما يربطه مصدره ببند مرتجع مشتريات فعلي فقط، ولا تلمس
حركة مصدرها آخر، وتشغيلها الثاني لا يغيّر شيئًا.
"""

import datetime
import importlib
from decimal import Decimal

from django.apps import apps
from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseReturn, PurchaseReturnLine
from retail.models import Product, StockMovement
from retail.tests import make_company

# اسم الوحدة يبدأ برقم، فلا يُستورد بـ`from ... import`.
migration_module = importlib.import_module("purchasing.migrations.0022_reclassify_purchase_return_movements")

TODAY = datetime.date.today()


class ReclassifyPurchaseReturnMovementsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="PR-KIND-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        self.purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            return_date=TODAY,
            created_by=self.user,
        )
        self.line = PurchaseReturnLine.objects.create(
            purchase_return=self.purchase_return,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("10"),
        )

    def _movement(self, *, kind, source_type, source_id, product=None):
        return StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=product or self.product,
            kind=kind,
            quantity=Decimal("-2"),
            unit_cost=Decimal("10"),
            source_type=source_type,
            source_id=str(source_id),
            movement_date=TODAY,
        )

    def _run(self):
        migration_module.reclassify_purchase_return_movements(apps, None)

    def test_old_independent_return_movement_is_reclassified(self):
        movement = self._movement(kind="SALE", source_type="purchase_return", source_id=self.line.pk)
        self._run()
        movement.refresh_from_db()
        self.assertEqual(movement.kind, StockMovement.Kind.PURCHASE_RETURN)

    def test_movement_with_other_source_is_untouched(self):
        other = self._movement(kind="SALE", source_type="sales_invoice", source_id="INV-1")
        unknown = self._movement(kind="SALE", source_type="purchase_return", source_id="999999")
        self._run()
        other.refresh_from_db()
        unknown.refresh_from_db()
        self.assertEqual(other.kind, StockMovement.Kind.SALE)
        self.assertEqual(unknown.kind, StockMovement.Kind.SALE)

    def test_second_run_changes_nothing(self):
        movement = self._movement(kind="SALE", source_type="purchase_return", source_id=self.line.pk)
        self._run()
        movement.refresh_from_db()
        self.assertEqual(movement.kind, StockMovement.Kind.PURCHASE_RETURN)
        self._run()
        movement.refresh_from_db()
        self.assertEqual(movement.kind, StockMovement.Kind.PURCHASE_RETURN)
        self.assertFalse(
            StockMovement.objects.filter(
                kind="SALE", source_type="purchase_return", source_id=str(self.line.pk)
            ).exists()
        )
