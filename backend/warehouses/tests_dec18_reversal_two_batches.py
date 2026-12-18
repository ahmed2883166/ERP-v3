"""مراجعة خارجية على M-092 — تحويل ببندين لنفس الصنف في تشغيلتين.

الاسترجاع كان يختار طبقات العكس بالصنف وحده وبنفس الخطة لكل بند، فبند
ثانٍ لنفس الصنف كان يأخذ تواريخ الأول وتتكرر التواريخ على الطبقات.
الآن المطابقة بند بند: الصنف + رقم التشغيلة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, StockCostLayer
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer


class ReversalTwoBatchesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RB-A", name="المصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="RB-B", name="الوجهة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بتشغيلتين",
            sku="RB-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.old_date = datetime.date.today() - datetime.timedelta(days=90)
        self.mid_date = datetime.date.today() - datetime.timedelta(days=30)
        self.batch_old = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="B-OLD",
            expiry_date=self.old_date + datetime.timedelta(days=365),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        self.batch_mid = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="B-MID",
            expiry_date=self.mid_date + datetime.timedelta(days=365),
            quantity=Decimal("10"),
            unit_cost=Decimal("70"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="RB-OLD",
            warehouse=self.wh_a,
            batch=self.batch_old,
            movement_date=self.old_date,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("70"),
            source_type="test",
            source_id="RB-MID",
            warehouse=self.wh_a,
            batch=self.batch_mid,
            movement_date=self.mid_date,
        )

    def test_each_line_keeps_its_own_batch_date(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="WT-RB-1",
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        WarehouseTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal("10"), batch=self.batch_old
        )
        WarehouseTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal("10"), batch=self.batch_mid
        )
        post_warehouse_transfer(transfer, created_by=self.user)
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")

        returned = {
            layer.batch.batch_number: layer.received_date
            for layer in StockCostLayer.objects.filter(
                company=self.company, warehouse=self.wh_a, product=self.product, quantity__gt=0
            )
            if layer.batch_id
        }
        self.assertEqual(returned["B-OLD"], self.old_date)
        self.assertEqual(returned["B-MID"], self.mid_date)
        # رصيد المصدر كما كان: 20 وحدة في طبقتين مفتوحتين (تشغيلة لكل بند).
        open_layers = StockCostLayer.objects.filter(
            company=self.company, warehouse=self.wh_a, product=self.product, quantity__gt=0
        )
        self.assertEqual(sum((row.quantity for row in open_layers), Decimal("0")), Decimal("20"))
        for batch_number, quantity in (("B-OLD", Decimal("10")), ("B-MID", Decimal("10"))):
            self.assertEqual(
                sum(
                    (row.quantity for row in open_layers if row.batch_id and row.batch.batch_number == batch_number),
                    Decimal("0"),
                ),
                quantity,
            )
