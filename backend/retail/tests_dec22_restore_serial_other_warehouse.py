"""سيريال الصنف عند الإرجاع لمخزن آخر — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #٩: في `restore_stock_layers`، فرع «الإرجاع لمخزن
مختلف عن مخزن الصرف» كان يمرّر التشغيلة (batch) ولا يمرّر السيريال
(`serial=serial_arg`) — بخلاف فرعي الإرجاع الآخرين. فتُنشأ طبقة تكلفة بلا
سيريال في المخزن المستلم، وتُصرف الوحدة بترتيب FIFO لا بالتكلفة بعينها عند
إعادة بيع السيريال نفسه.
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock_detail, receive_stock, restore_stock_layers
from retail.models import Product, ProductSerial, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse


class RestoreSerialToOtherWarehouseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SER-A", name="مخزن أ"
        )
        self.warehouse_b = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SER-B", name="مخزن ب"
        )
        self.product = Product.objects.create(
            company=self.company,
            name="جهاز بسيريال",
            sku="SER-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
            tracking_mode="SERIAL",
        )
        self.serial = ProductSerial.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            serial_number="SN-1001",
            status=ProductSerial.Status.AVAILABLE,
        )

    def test_restored_layer_keeps_its_serial_in_the_destination_warehouse(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            warehouse=self.warehouse_a,
            serial=self.serial,
            created_by=self.user,
        )
        _total, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            warehouse=self.warehouse_a,
            created_by=self.user,
        )
        self.assertEqual(breakdown[0]["serial_id"], self.serial.pk)

        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            breakdown=breakdown,
            warehouse=self.warehouse_b,
            created_by=self.user,
        )

        layer = StockCostLayer.objects.get(
            company=self.company, branch=self.branch, product=self.product, warehouse=self.warehouse_b
        )
        self.assertEqual(layer.serial_id, self.serial.pk)
