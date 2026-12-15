"""عكس تحويل مخازن بمستند عكسي مربوط بالأصل (البند ٤).

المراجعة: عكس التحويل كان يخصم FIFO من مخزن الوجهة (فيأخذ من أقدم
طبقة فيه) بدل طبقات التحويل الأصلي نفسه. المثال المرجعي: الوجهة
فيها طبقة قديمة 7 × 100 = 700، والتحويل المنقول 4 × 50 = 200؛
العكس الصحيح يخصم 200 ويترك الـ700 كما هي.
"""

import datetime
import itertools
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer

_SEQ = itertools.count(1)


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


def _receive(company, branch, product, qty, cost, warehouse):
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        source_type="test",
        source_id=f"{product.sku}-{next(_SEQ)}",
        warehouse=warehouse,
    )


class WarehouseTransferReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RVA", name="المصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="RVB", name="الوجهة")
        self.product = _product(self.company, "REV-1")
        self.today = datetime.date.today()

    def _transfer(self, qty, number="WT-R1"):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(str(qty)))
        return post_warehouse_transfer(transfer, created_by=self.user)

    def test_reversal_consumes_original_transfer_layers_not_destination_fifo(self):
        """700 مقابل 400: العكس يخصم 200 (طبقات التحويل) لا 400 (FIFO الوجهة)."""
        _receive(self.company, self.branch, self.product, 7, 100, self.wh_b)
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = self._transfer(4)
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, 11)

        reversal = reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ في إدخال التحويل")
        self.assertEqual(reversal.reverses_id, transfer.pk)
        self.assertEqual(reversal.from_warehouse_id, self.wh_b.pk)
        self.assertEqual(reversal.to_warehouse_id, self.wh_a.pk)
        line = reversal.lines.get()
        self.assertEqual(line.unit_cost, Decimal("50.0000"))

        # طبقة الوجهة القديمة (7 × 100) لم تُمس — لو عكسنا FIFO كانت نقصت 4 منها.
        old_layer = StockCostLayer.objects.get(
            branch=self.branch, warehouse=self.wh_b, product=self.product, unit_cost=Decimal("100.0000")
        )
        self.assertEqual(old_layer.quantity, Decimal("7"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("7")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("4")
        )
        self.assertEqual(
            StockCostLayer.objects.filter(
                branch=self.branch, warehouse=self.wh_b, product=self.product, unit_cost=Decimal("50.0000")
            )
            .first()
            .quantity,
            Decimal("0"),
        )

    def test_cross_branch_transfer_can_be_reversed(self):
        """تحويل بين فرعين ثم عكسه: المستند العكسي يخصم من مخزن الوجهة بفرعه."""
        from core.models import Branch

        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        wh_c = Warehouse.objects.create(
            company=self.company, branch=branch2, code="RVC", name="مخزن الفرع الثاني", is_default=True
        )
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number="WT-X1",
            from_warehouse=self.wh_a,
            to_warehouse=wh_c,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("4"))
        transfer = post_warehouse_transfer(transfer, created_by=self.user)
        reversal = reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ في التحويل")
        self.assertEqual(reversal.branch_id, branch2.pk)
        self.assertEqual(Stock.objects.get(branch=branch2, warehouse=wh_c, product=self.product).quantity, Decimal("0"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("4")
        )
        self.assertEqual(reversal.lines.get().unit_cost, Decimal("50.0000"))

    def test_reversal_rejected_when_transfer_layers_partially_consumed(self):
        """صُرف جزء من الكمية المنقولة في الوجهة: لا سقوط على سعر الشراء."""
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = self._transfer(4)
        # طبقة قديمة أخرى في الوجهة: صرف 6 يستهلك طبقة التحويل (4) و2 من القديمة،
        # فيبقى رصيد المخزن 8 لكن طبقات التحويل صفر.
        _receive(self.company, self.branch, self.product, 10, 70, self.wh_b)
        from retail.costing import consume_stock

        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("6"),
            warehouse=self.wh_b,
        )
        with self.assertRaisesMessage(ValueError, "طبقات التحويل"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")

    def test_avg_reversal_uses_document_cost_not_current_average(self):
        """AVG: العكس بتكلفة مستند التحويل لا بمتوسط الوجهة الحالي."""
        from retail.costing import consume_stock, receive_stock

        product = Product.objects.create(
            company=self.company,
            name="صنف متوسط",
            sku="REV-AVG",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="avg-seed",
            warehouse=self.wh_a,
        )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number="WT-AVG1",
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("10"))
        transfer = post_warehouse_transfer(transfer, created_by=self.user)
        self.assertEqual(transfer.lines.get().unit_cost, Decimal("10.0000"))
        # الوجهة تستلم كمية أخرى بسعر مختلف فيتغيّر متوسطها إلى 15.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("20"),
            source_type="test",
            source_id="avg-later",
            warehouse=self.wh_b,
        )
        from retail.costing import stock_value

        before = stock_value(self.company, self.branch, product, warehouse=self.wh_b)
        reversal = reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")
        after = stock_value(self.company, self.branch, product, warehouse=self.wh_b)
        self.assertEqual(reversal.lines.get().unit_cost, Decimal("10.0000"))
        self.assertEqual(before - after, Decimal("100.00"))

    def test_reversal_of_same_transfer_twice_is_rejected(self):
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = self._transfer(4)
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")
        with self.assertRaisesMessage(ValueError, "معكوس بالفعل"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")

    def test_reversal_requires_posted_transfer(self):
        draft = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number="WT-D1",
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(transfer=draft, product=self.product, quantity=Decimal("1"))
        with self.assertRaisesMessage(ValueError, "تحويل مرحّل"):
            reverse_warehouse_transfer(draft, created_by=self.user, reason="خطأ")

    def test_reversal_requires_reason(self):
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = self._transfer(4)
        with self.assertRaisesMessage(ValueError, "سبب"):
            reverse_warehouse_transfer(transfer, created_by=self.user)

    def test_reversal_rejected_when_transferred_quantity_already_consumed(self):
        """صُرف جزء من الكمية في الوجهة: لا تكفي طبقات التحويل الأصلية."""
        _receive(self.company, self.branch, self.product, 4, 50, self.wh_a)
        transfer = self._transfer(4)
        # صرف 3 من الوجهة (FIFO يستهلك طبقة التحويل الوحيدة).
        from retail.costing import consume_stock

        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            warehouse=self.wh_b,
        )
        with self.assertRaisesMessage(ValueError, "غير كافية"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ")
