"""تحويل بين فرعين بخطوتي شحن/استلام لصنف متتبع بالتشغيلة.

العيب الذي يغلقه هذا الملف: الشحن كان ينقل الكمية إلى المخزن العابر
بلا تشغيلة، والاستلام ينقلها إلى الوجهة بلا تشغيلة كذلك، بينما
`receive_batch` يزيد رصيد تشغيلة الوجهة. النتيجة: رصيد تشغيلة في
الوجهة بلا طبقات موسومة بها، فيُرفض البيع من التشغيلة بـ«طبقات تكلفة
التشغيلة غير كافية» رغم وجود الكمية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import consume_stock, receive_stock
from retail.models import Product, ProductBatch, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import receive_stock_transfer, ship_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


class StockTransferBatchLayerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh_1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="STB1", name="مخزن الفرع الأول", is_default=True
        )
        cls.wh_2 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="STB2", name="مخزن الفرع الثاني", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بتشغيلة",
            sku="ST-BATCH",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.product.refresh_from_db()

    def _receive_batch(self, number, qty, cost, expiry=None, branch=None, warehouse=None):
        branch = branch or self.branch
        warehouse = warehouse or self.wh_1
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=branch,
            product=self.product,
            batch_number=number,
            expiry_date=expiry,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
        )
        receive_stock(
            company=self.company,
            branch=branch,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"{number}-{qty}",
            warehouse=warehouse,
            batch=batch,
        )
        return batch

    def _transfer(self, qty, *, from_branch, to_branch, from_wh, to_wh, number, batch=None):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=from_branch,
            to_branch=to_branch,
            number=number,
            transfer_date=self.today,
            from_warehouse=from_wh,
            to_warehouse=to_wh,
        )
        line = StockTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal(str(qty)), batch=batch
        )
        return transfer, line

    def _ship_and_receive(self, transfer, line, qty):
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": str(qty)}],
            receipt_date=self.today,
            created_by=self.user,
        )

    def _tagged(self, branch, batch):
        return sum(
            (
                layer.quantity
                for layer in StockCostLayer.objects.filter(
                    company=self.company, branch=branch, product=self.product, batch=batch
                )
            ),
            Decimal("0"),
        )

    def test_destination_layers_carry_the_batch_and_sale_works(self):
        """تشغيلة واحدة: طبقات الوجهة موسومة ١٠، والبيع من التشغيلة يعدّي."""
        batch = self._receive_batch("B1", 10, 50)
        transfer, line = self._transfer(
            10,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_wh=self.wh_1,
            to_wh=self.wh_2,
            number="ST-B1",
            batch=batch,
        )
        self._ship_and_receive(transfer, line, 10)

        dest = ProductBatch.objects.get(
            company=self.company, branch=self.branch2, product=self.product, batch_number="B1"
        )
        self.assertEqual(dest.quantity, Decimal("10"))
        self.assertEqual(self._tagged(self.branch2, dest), Decimal("10"))
        # البيع من التشغيلة في فرع الوجهة: كان يترفض قبل الإصلاح.
        consume_stock(
            company=self.company,
            branch=self.branch2,
            product=self.product,
            quantity=Decimal("1"),
            batch=dest,
        )
        # الطبقة الموسومة بالتشغيلة هي التي نقصت (رصيد التشغيلة نفسه
        # يُخصم في مسار البيع عبر consume_batch، لا في محرك التكلفة).
        self.assertEqual(self._tagged(self.branch2, dest), Decimal("9"))

    def test_multiple_batches_keep_their_own_layers(self):
        """تشغيلتان في شحنة واحدة: كل شريحة تطلع موسومة بتشغيلتها وتكلفتها."""
        self._receive_batch("B1", 5, 50, expiry=datetime.date(2027, 1, 1))
        self._receive_batch("B2", 7, 70, expiry=datetime.date(2027, 6, 1))
        transfer, line = self._transfer(
            10,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_wh=self.wh_1,
            to_wh=self.wh_2,
            number="ST-B2",
        )
        self._ship_and_receive(transfer, line, 10)

        dest_1 = ProductBatch.objects.get(
            company=self.company, branch=self.branch2, product=self.product, batch_number="B1"
        )
        dest_2 = ProductBatch.objects.get(
            company=self.company, branch=self.branch2, product=self.product, batch_number="B2"
        )
        self.assertEqual((dest_1.quantity, dest_2.quantity), (Decimal("5"), Decimal("5")))
        self.assertEqual(self._tagged(self.branch2, dest_1), Decimal("5"))
        self.assertEqual(self._tagged(self.branch2, dest_2), Decimal("5"))
        # التكلفة تخص التشغيلة نفسها: 50 للأولى و70 للثانية.
        self.assertEqual(
            StockCostLayer.objects.get(
                company=self.company, branch=self.branch2, product=self.product, batch=dest_1, quantity__gt=0
            ).unit_cost,
            Decimal("50.0000"),
        )
        self.assertEqual(
            StockCostLayer.objects.get(
                company=self.company, branch=self.branch2, product=self.product, batch=dest_2, quantity__gt=0
            ).unit_cost,
            Decimal("70.0000"),
        )
        for dest in (dest_1, dest_2):
            consume_stock(
                company=self.company,
                branch=self.branch2,
                product=self.product,
                quantity=Decimal("1"),
                batch=dest,
            )

    def test_return_transfer_brings_quantity_and_layers_back(self):
        """تحويل عكسي (الوجهة ← الأصل): الكمية والطبقات ترجع صح."""
        batch = self._receive_batch("B1", 10, 50)
        transfer, line = self._transfer(
            10,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_wh=self.wh_1,
            to_wh=self.wh_2,
            number="ST-B3",
            batch=batch,
        )
        self._ship_and_receive(transfer, line, 10)

        dest = ProductBatch.objects.get(
            company=self.company, branch=self.branch2, product=self.product, batch_number="B1"
        )
        back, back_line = self._transfer(
            4,
            from_branch=self.branch2,
            to_branch=self.branch,
            from_wh=self.wh_2,
            to_wh=self.wh_1,
            number="ST-B4",
            batch=dest,
        )
        self._ship_and_receive(back, back_line, 4)

        batch.refresh_from_db()
        dest.refresh_from_db()
        self.assertEqual((batch.quantity, dest.quantity), (Decimal("4"), Decimal("6")))
        self.assertEqual(self._tagged(self.branch, batch), Decimal("4"))
        self.assertEqual(self._tagged(self.branch2, dest), Decimal("6"))
        self.assertEqual(
            Stock.objects.get(
                company=self.company, branch=self.branch, warehouse=self.wh_1, product=self.product
            ).quantity,
            Decimal("4"),
        )
