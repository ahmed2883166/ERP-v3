"""تقريب تكلفة التحويل: قيمة واحدة دقيقة للطرفين (البند ٨).

المثال المرجعي: 3 وحدات بتكلفة 1.2345 = 3.7035. القيمة المرحّلة
بالقرش 3.70، وطبقات الوجهة كانت تُنشأ بـ3.7035 فيزيد رصيد الوجهة
عن قيد 1200 بكسر قرش. الآن طبقات الوجهة تُضبط على القيمة المرحّلة
بالقرش نفسها، وفرق التقريب يُرجَع للمستدعي ليُرحَّل على 5100 إن
بلغ قرشًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import transfer_stock
from retail.models import Product, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


class TransferRoundingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="TR1", name="مخزن أول", is_default=True
        )
        cls.wh2 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="TR2", name="مخزن ثانٍ", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف TR-1",
            sku="TR-1",
            purchase_price=Decimal("1.2345"),
            sale_price=Decimal("2"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.product.refresh_from_db()
        self.wh1.refresh_from_db()
        self.wh2.refresh_from_db()

    def _seed_layer(self, qty, cost):
        """طبقة بتكلفة أربع منازل قيمتها كسر قرش (1.2345 × 3 = 3.7035)."""
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.wh1,
            product=self.product,
            quantity=Decimal(str(qty)),
        )
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.wh1,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id="seed-tr-1",
        )

    def test_destination_layers_carry_the_rounded_transfer_value(self):
        """3 × 1.2345: الوجهة تساوي 3.70 بالقرش لا 3.7035."""
        self._seed_layer(3, "1.2345")
        detail = transfer_stock(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            product=self.product,
            quantity=Decimal("3"),
            source_type="stock_transfer",
            source_id="TRF-R1",
            from_warehouse=self.wh1,
            to_warehouse=self.wh2,
            detail=True,
        )
        self.assertEqual(detail["total"], Decimal("3.70"))
        self.assertEqual(detail["exact_total"], Decimal("3.7035"))
        dest_layers = StockCostLayer.objects.filter(branch=self.branch2, product=self.product)
        dest_value = sum((layer.quantity * layer.unit_cost for layer in dest_layers), Decimal("0"))
        self.assertEqual(dest_value, Decimal("3.7035"))
        self.assertEqual(detail["rounding_difference"], Decimal("0.0035"))
        self.assertEqual(Stock.objects.get(branch=self.branch2, product=self.product).quantity, Decimal("3"))

    def test_journal_matches_destination_value(self):
        """قيد 1200 للوجهة يساوي قيمة طبقات الوجهة بالقرش."""
        self._seed_layer(3, "1.2345")
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_warehouse=self.wh1,
            to_warehouse=self.wh2,
            transfer_date=datetime.date.today(),
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("3"))
        transfer = post_stock_transfer(transfer, created_by=self.user)
        dest_layers = StockCostLayer.objects.filter(branch=self.branch2, product=self.product)
        dest_value = sum((layer.quantity * layer.unit_cost for layer in dest_layers), Decimal("0"))
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.filter(source_type="stock_transfer", source_id=transfer.number).first()
        self.assertIsNotNone(entry)
        debit_1200 = sum(
            (
                line.debit
                for line in entry.lines.select_related("account")
                if line.account.code == "1200" and line.branch_id == self.branch2.pk
            ),
            Decimal("0"),
        )
        self.assertEqual(debit_1200, Decimal("3.70"))
        self.assertEqual(dest_value, Decimal("3.7035"))
        self.assertEqual(transfer.lines.get().unit_cost, Decimal("1.2333"))
