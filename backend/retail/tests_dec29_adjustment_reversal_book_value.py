"""عكس زيادة الجرد يرجّع القيمة الدفترية مع الكمية.

العيب (مراجعة أحمد): عكس بند زيادة في تسوية المخزون كان ينقص كمية الطبقات
و`Stock.quantity` ويعكس القيد، لكن **لا ينقص `Stock.book_value`** — فيبقى
سجل المخزون أعلى من الأستاذ بقيمة الزيادة المعكوسة، وفرق المطابقة دائم.

الحارس: رصيد افتتاحي ١٠٬٠٠٠ + زيادة ١٬٠٠٠ → عكس ⇒ book_value ١٠٬٠٠٠،
الكمية والطبقات كما كانت، وتقرير المطابقة صفر فرق.

الرصيد الافتتاحي يُنشأ بمستنده (`create_opening_stock`) لا بـ`receive_stock`:
الأول يقيّد 1200/3100، فتصير مطابقة القيمة الدفترية مع الأستاذ ذات معنى —
`receive_stock` يحرّك المخزون بلا قيد، فيظهر فرق ١٠٬٠٠٠ في كل الأحوال.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from reports.services import inventory_book_value_reconciliation
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockCostLayer
from retail.services import create_opening_stock, post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class AdjustmentReversalBookValueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BV-ADJ", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف زيادة",
            sku="ADJ-BV-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        create_opening_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("1000"),
            opening_date=datetime.date(2026, 1, 1),
            warehouse=cls.warehouse,
            created_by=cls.user,
        )

    def setUp(self):
        self.product.refresh_from_db()

    def _stock(self):
        return Stock.objects.get(company=self.company, branch=self.branch, product=self.product)

    def _layers_total(self):
        return sum(
            (
                layer.quantity * layer.unit_cost
                for layer in StockCostLayer.objects.filter(
                    company=self.company, branch=self.branch, product=self.product
                )
            ),
            Decimal("0"),
        )

    def test_reversing_a_gain_restores_the_book_value(self):
        self.assertEqual(Decimal(self._stock().book_value), Decimal("10000.00"))

        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            adjustment_date=datetime.date(2026, 1, 5),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("11"),
            unit_cost=Decimal("1000"),
            warehouse=self.warehouse,
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        stock = self._stock()
        self.assertEqual(Decimal(stock.book_value), Decimal("11000.00"), "الزيادة لم تزد القيمة الدفترية")
        self.assertEqual(Decimal(stock.quantity), Decimal("11"))

        reverse_stock_adjustment(adjustment, user=self.user, reason="زيادة سُجّلت بالخطأ")

        stock = self._stock()
        self.assertEqual(Decimal(stock.quantity), Decimal("10"), "الكمية لم ترجع")
        self.assertEqual(Decimal(stock.book_value), Decimal("10000.00"), "القيمة الدفترية لم ترجع مع العكس")
        self.assertEqual(self._layers_total(), Decimal("10000.00"), "قيمة الطبقات لم ترجع")

        report = inventory_book_value_reconciliation(self.company)
        self.assertEqual(Decimal(report["difference"]), Decimal("0.00"), "المطابقة بها فرق بعد العكس")
        control = get_account(self.company, "1200")
        net = sum((line.debit - line.credit for line in control.journal_lines.all()), Decimal("0"))
        self.assertEqual(net, Decimal("10000.00"), "رصيد 1200 لا يطابق قيمة المخزون")
