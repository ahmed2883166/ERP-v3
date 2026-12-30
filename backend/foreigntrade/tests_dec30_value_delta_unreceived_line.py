"""فرق قيمة الشحنة بعد الاستلام: بند لم يُستلم لا يأخذ نصيبًا من التكلفة.

قبل الإصلاح كان ``received_quantity = money(line.received_quantity or 0) or quantity``
في ``post_value_delta``: بند مسجَّل صفر (بيانات قديمة/مستوردة/تعديل مباشر)
يأخذ نسبة ١، فيُرحَّل نصيبه الكامل من تكلفة الشحن إلى المخزون وتكلفة
المبيعات — بضاعة لم تدخل المخزن. ولأنه لا رصيد له في المخزن،
``adjust_stock_value`` يرد صفرًا فيقع النصيب كله على حساب تكلفة المبيعات:
مصروف مبيعات لوهم.

وشحنة قديمة (خُتم استلامها قبل تتبع المستلَم لكل بند، فكل بنودها صفر) كانت
نسبتها تُحسب صفرًا فيرفض القيد «غير متوازن» لأن بنودها رحّلت نصيبها كاملًا؛
صارت تُقرأ نسبتها ١ كما كانت.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import Shipment, ShipmentCost, ShipmentLine
from foreigntrade.services import post_value_delta, receive_shipment
from foreigntrade.tests import TradeBase, _balances, stock_value
from retail.accounts import resolve_product_accounts
from retail.models import Product


class ValueDeltaUnreceivedLineTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.product_b = Product.objects.create(
            company=self.company,
            name="صنف لم تُستلم منه الشحنة",
            sku="IMP-B",
            purchase_price=Decimal("300"),
            sale_price=Decimal("400"),
            tax_rate=Decimal("0"),
        )
        self.accounts = resolve_product_accounts(self.company, product=self.product)

    def _shipment(self, lines):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة تعديل قيمة",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            bill_of_lading_no="BL-001",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        for product, quantity, unit_price in lines:
            ShipmentLine.objects.create(
                shipment=shipment,
                product=product,
                quantity=Decimal(quantity),
                unit_price=Decimal(unit_price),
            )
        return shipment

    def test_unreceived_line_takes_no_share_of_a_late_cost(self):
        # ١٠٠ × ١٠ دولار × ٥٠ = ٥٠٬٠٠٠ للصنف أ.
        shipment = self._shipment([(self.product, "100", "10")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        # بيانات غير متسقة: بند للصنف ب (٣٠ × ٥٠٠ = ١٥٬٠٠٠) أُضيف بعد
        # الاستلام ولم تدخل بضاعته المخزن.
        ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product_b,
            quantity=Decimal("30"),
            unit_price=Decimal("10"),
        )
        # شحن ١٬٠٠٠: نصيب أ ٧٦٩٫٢٣ (١٠٠٠ × ٥٠٬٠٠٠ ÷ ٦٥٬٠٠٠).
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))

        post_value_delta(shipment.pk, company=self.company, actor=self.admin, reason="شحن متأخر")

        self.assertEqual(_balances(self.company, self.accounts["inventory_account"].code), Decimal("50769.23"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50769.23"))
        # لا بضاعة للصنف ب في المخزن ولا نصيب لها في التكلفة.
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("0.00"))
        self.assertEqual(_balances(self.company, self.accounts["cogs_account"].code), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-769.23"))

    def test_legacy_receipt_still_takes_the_full_share(self):
        # شحنة قديمة: خُتم استلامها وكل بنودها صفر (المستلَم لكل بند لم يكن
        # يُسجَّل). نصيبها من الشحن ١٬٠٠٠ كامل، والقيد متوازن.
        shipment = self._shipment([(self.product, "100", "10")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        ShipmentLine.objects.filter(shipment=shipment).update(received_quantity=Decimal("0"))
        shipment.refresh_from_db()
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))

        post_value_delta(shipment.pk, company=self.company, actor=self.admin, reason="شحن متأخر")

        self.assertEqual(_balances(self.company, self.accounts["inventory_account"].code), Decimal("51000.00"))
        self.assertEqual(_balances(self.company, self.accounts["cogs_account"].code), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1000.00"))
