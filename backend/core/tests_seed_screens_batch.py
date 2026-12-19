"""بيانات العرض: دفعات المنتج المتتبع بالدفعات تُستلم استلامًا حقيقيًا.

العيب: `seed_screens` كان يكتب `ProductBatch.quantity` مباشرة بلا طبقة
تكلفة ولا صف مخزون، فأي صرف من بيانات العرض يفشل بـ«المتاح 0» لأن محرك
التكلفة يقرأ الطبقات لا حقل الكمية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.management.commands.seed_screens import Command
from retail.costing import consume_stock
from retail.models import ProductBatch, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse


class SeedScreensBatchStockTests(TestCase):
    def _command(self):
        command = Command()
        command._today = datetime.date.today()
        command._say = lambda *args, **kwargs: None
        return command

    def test_demo_batches_carry_cost_layers_and_can_be_consumed(self):
        company, branch, user = make_company()
        warehouse = Warehouse.objects.create(
            company=company, branch=branch, code="SEED", name="مخزن العرض", is_default=True
        )
        ctx = {"company": company, "branch": branch, "warehouse": warehouse, "owner": user}
        self._command()._products(ctx)

        batch = ProductBatch.objects.get(company=company, batch_number="BATCH-2026-01")
        layered = sum((layer.quantity for layer in StockCostLayer.objects.filter(batch=batch)), Decimal("0"))
        self.assertEqual(batch.quantity, Decimal("120"))
        self.assertEqual(layered, Decimal("120"))

        # صرف وحدة من بيانات العرض ينجح بتكلفة حقيقية.
        total = consume_stock(
            company=company,
            branch=branch,
            product=batch.product,
            quantity=Decimal("1"),
            warehouse=warehouse,
            batch=batch,
            created_by=user,
        )
        self.assertGreater(total, Decimal("0"))
        remaining_layers = sum((layer.quantity for layer in StockCostLayer.objects.filter(batch=batch)), Decimal("0"))
        self.assertEqual(remaining_layers, Decimal("119"))

        # تشغيل البيانات مرة ثانية لا يضاعف الرصيد (لا استلام جديد فوق الطبقات).
        self._command()._products(ctx)
        self.assertEqual(
            sum((layer.quantity for layer in StockCostLayer.objects.filter(batch=batch)), Decimal("0")),
            Decimal("119"),
        )
