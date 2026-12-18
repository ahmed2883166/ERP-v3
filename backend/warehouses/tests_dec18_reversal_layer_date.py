"""بند M-092 — عكس التحويل لا يعيد ترتيب FIFO.

الكمية الراجعة كانت تُنشئ طبقة بتاريخ يوم العكس (أحدث طبقة)، فيصرف
البيع اللاحق الطبقات الأقدم الباقية قبلها وتختلف تكلفة البيع عما كانت
قبل التحويل. الآن تُحفظ تواريخ طبقات المصدر على بند التحويل عند
الترحيل (source_layer_dates) ويرجعها العكس بتاريخها الأصلي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock
from retail.models import Product, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer


class TransferReversalLayerDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RLD-A", name="المصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="RLD-B", name="الوجهة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عكس",
            sku="RLD-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        self.old_date = datetime.date.today() - datetime.timedelta(days=60)
        self.mid_date = datetime.date.today() - datetime.timedelta(days=30)
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="OLD",
            warehouse=self.wh_a,
            movement_date=self.old_date,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("70"),
            source_type="test",
            source_id="MID",
            warehouse=self.wh_a,
            movement_date=self.mid_date,
        )

    def test_reversed_quantity_keeps_original_layer_date(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="WT-RLD-1",
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        line = WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("10"))
        post_warehouse_transfer(transfer, created_by=self.user)
        line.refresh_from_db()
        self.assertEqual(len(line.source_layer_dates), 1)
        self.assertEqual(line.source_layer_dates[0]["received_date"], self.old_date.isoformat())
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ في التحويل")

        returned = StockCostLayer.objects.filter(
            company=self.company, warehouse=self.wh_a, product=self.product, quantity__gt=0
        ).order_by("received_date", "id")
        self.assertEqual(returned.first().received_date, self.old_date)
        cost = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            source_type="test_sale",
            source_id="S-1",
            warehouse=self.wh_a,
        )
        # الصرف يأخذ الطبقة القديمة (50) أولًا — لا طبقة العكس بتاريخ اليوم.
        self.assertEqual(cost, Decimal("500.00"))

    def test_repeated_product_and_batch_preserves_all_consumed_layers(self):
        from retail.tracking import receive_batch

        self.product.tracking_mode = Product.TrackingMode.BATCH
        self.product.save(update_fields=["tracking_mode"])
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="REPEAT",
            expiry_date=self.mid_date + datetime.timedelta(days=365),
            quantity=Decimal("15"),
            unit_cost=Decimal("50"),
        )
        layers = list(
            StockCostLayer.objects.filter(warehouse=self.wh_a, product=self.product).order_by("received_date")
        )
        StockCostLayer.objects.filter(pk__in=[layer.pk for layer in layers]).update(batch=batch)
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        # البند الأول يستهلك 10 من الطبقة الأولى و2 من الثانية؛ الثاني يستهلك 2 من الثانية.
        first = WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=12, batch=batch)
        second = WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=2, batch=batch)
        post_warehouse_transfer(transfer, created_by=self.user)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual([x["source_layer_id"] for x in first.source_layer_dates], [layer.pk for layer in layers])
        self.assertEqual([Decimal(x["quantity"]) for x in first.source_layer_dates], [Decimal("10"), Decimal("2")])
        self.assertEqual([x["source_layer_id"] for x in second.source_layer_dates], [layers[1].pk])
        all_destination_ids = {x["destination_layer_id"] for x in first.source_layer_dates + second.source_layer_dates}
        self.assertEqual(len(all_destination_ids), 3)
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")
        left = list(
            StockCostLayer.objects.filter(warehouse=self.wh_a, product=self.product, quantity__gt=0)
            .order_by("received_date", "id")
            .values_list("pk", "received_date", "quantity", "unit_cost")
        )
        self.assertEqual(
            left,
            [
                (layers[0].pk, self.old_date, Decimal("10"), Decimal("50")),
                (layers[1].pk, self.mid_date, Decimal("5"), Decimal("70")),
            ],
        )
        self.assertFalse(StockCostLayer.objects.filter(pk__in=all_destination_ids, quantity__gt=0).exists())
        cost = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("11"),
            warehouse=self.wh_a,
            batch=batch,
        )
        self.assertEqual(cost, Decimal("570.00"))
