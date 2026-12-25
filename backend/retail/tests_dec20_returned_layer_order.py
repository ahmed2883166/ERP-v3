"""تثبيت قاعدة ترتيب طبقات FIFO للطبقة الراجعة (تقرير تجاري 5 سنوات، بند 1).

المراجعة لاحظت فرق 60 بين تكلفة 2023 والنموذج اليدوي، والسبب أن ترتيب
FIFO يمشي على **تاريخ استلام الطبقة الأصلي** (`retail/costing.py:81`)،
فطبقة تعود بمرتجع/تحويل راجع تحمل تاريخ استلامها القديم وتُستهلك قبل
طبقات أحدث منها — لا تُلحق بآخر الطابور.

السلوك مقصود ومتماسك (المجموع عبر السنوات محفوظ)، لكنه يفاجئ المحاسب
الذي يحسب يدويًا. هذا التست يثبّته صريحًا حتى لا يتغيّر بصمت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse


class ReturnedLayerOrderTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="FIFO1", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="FIFO-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _receive(self, qty, cost, day):
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            warehouse=self.warehouse,
            movement_date=day,
        )

    def test_returned_layer_keeps_its_old_date_and_goes_before_newer_layers(self):
        jan = datetime.date(2026, 1, 5)
        feb = datetime.date(2026, 2, 5)
        self._receive(10, 50, jan)  # طبقة أصلية قديمة
        self._receive(10, 60, feb)  # طبقة أحدث
        # طبقة راجعة (مرتجع/تحويل راجع) تحمل تاريخ استلامها الأصلي يناير.
        self._receive(2, 50, jan)

        result = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("12"),
            warehouse=self.warehouse,
            movement_date=datetime.date(2026, 3, 1),
        )
        # 10 من يناير + 2 من الطبقة الراجعة (تاريخها يناير) — لا تمس الطبقة الأحدث.
        cost = result["cost"] if isinstance(result, dict) else result
        self.assertEqual(Decimal(str(cost)), Decimal("600.00"))
        # استُهلكت طبقتا يناير كاملتين (10 + 2)، والمتبقي 10 وحدات من
        # طبقة فبراير بتكلفتها 60 = 600 — الطبقة الأحدث لم تُمسّ.
        self.assertEqual(
            stock_value(self.company, self.branch, self.product, warehouse=self.warehouse), Decimal("600.00")
        )
