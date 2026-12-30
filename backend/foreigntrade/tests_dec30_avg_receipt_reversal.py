"""عكس استلام شحنة لصنف بتقييم المتوسط المرجح — يرجع المتوسط كما كان.

قبل الإصلاح كان عكس استلام الشحنة يمرّ على ``consume_stock`` بطبقات المستند
(``layer_source`` + ``strict_layers``)، واستلام المتوسط لا ينشئ طبقات تكلفة
أصلًا، فكان كل عكس لصنف متوسط يُرفض: «طبقات المستند الأصلي لم تعد تكفي».

القرار المحاسبي: العكس يسحب **بقيمة الاستلام الأصلية نفسها** (الكمية × تكلفة
الاستلام المسجلة على البند)، لا بمتوسط المخزون الحالي. الاستلام أضاف قيمة
محددة، وسحب نفس القيمة بالضبط يُرجع متوسط الرصيد الباقي كما كان بالقرش؛
السحب بالمتوسط الحالي كان يغيّر متوسط رصيد لم يتغيّر.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import Shipment, ShipmentLine
from foreigntrade.services import receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase, _balances, stock_value
from retail.models import Product, Stock


class AvgShipmentReversalTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.avg_product = Product.objects.create(
            company=self.company,
            name="صنف متوسط مرجح",
            sku="IMP-AVG",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            cost_method="AVG",
        )

    def _shipment(self, lines):
        """شحنة ببنود (صنف، كمية، سعر وحدة بالدولار) — سعر الصرف ٥٠."""
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة اختبار",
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

    def _stock(self):
        return Stock.objects.get(company=self.company, branch=self.branch, product=self.avg_product)

    def test_average_and_value_return_to_pre_receipt_state(self):
        # رصيد سابق: ١٠ × ١٠ دولار × ٥٠ = ٥٬٠٠٠ جنيه، المتوسط ٥٠٠.
        before = self._shipment([(self.avg_product, "10", "10")])
        receive_shipment(before.pk, company=self.company, actor=self.admin)
        self.assertEqual(self._stock().average_cost, Decimal("500"))

        # استلام جديد: ٥ × ١٢ دولار × ٥٠ = ٣٬٠٠٠ ← المتوسط (٥٬٠٠٠+٣٬٠٠٠)÷١٥.
        shipment = self._shipment([(self.avg_product, "5", "12")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(self._stock().quantity, Decimal("15"))
        self.assertEqual(self._stock().average_cost, Decimal("533.3333"))

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الاستلام")

        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("10"))
        # المتوسط رجع ٥٠٠ بالقرش، والقيمة ١٠ × ٥٠٠ = ٥٬٠٠٠.
        self.assertEqual(stock.average_cost, Decimal("500"))
        self.assertEqual(stock.book_value, Decimal("5000.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.avg_product), Decimal("5000.00"))
        # ذمة المورد الأجنبي: شحنة الاستلام عُكست، وذمة الشحنة السابقة باقية.
        self.assertEqual(_balances(self.company, "2000"), Decimal("-5000.00"))

    def test_stock_empties_and_average_is_cleared(self):
        # استلام وحده: ٥ × ١٢ دولار × ٥٠ = ٣٬٠٠٠، المتوسط ٦٠٠.
        shipment = self._shipment([(self.avg_product, "5", "12")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(self._stock().average_cost, Decimal("600"))

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الاستلام")

        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("0"))
        # رصيد صفري بمتوسط قديم يقرأه أي تقرير كأن للصف قيمة.
        self.assertEqual(stock.average_cost, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.avg_product), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

    def test_second_of_two_receipts_reversed_restores_the_first_average(self):
        # استلام أول: ١٠ × ١٠ دولار = ٥٠٠ للوحدة ← ٥٬٠٠٠.
        first = self._shipment([(self.avg_product, "10", "10")])
        receive_shipment(first.pk, company=self.company, actor=self.admin)
        self.assertEqual(self._stock().average_cost, Decimal("500"))

        # استلام ثانٍ بثمانية أغلى: ١٠ × ١٤ دولار = ٧٠٠ للوحدة ← المتوسط ٦٠٠.
        second = self._shipment([(self.avg_product, "10", "14")])
        receive_shipment(second.pk, company=self.company, actor=self.admin)
        self.assertEqual(self._stock().quantity, Decimal("20"))
        self.assertEqual(self._stock().average_cost, Decimal("600"))

        reverse_shipment_receipt(second.pk, company=self.company, actor=self.admin, reason="سعر خاطئ")

        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("10"))
        self.assertEqual(stock.average_cost, Decimal("500"))
        self.assertEqual(stock_value(self.company, self.branch, self.avg_product), Decimal("5000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-5000.00"))

    def test_fifo_products_still_reverse_through_their_own_layers(self):
        # لا تغيير في مسار FIFO: ١٠٠ × ١٠ دولار × ٥٠ = ٥٠٬٠٠٠ تُعكس كاملة.
        shipment = self._shipment([(self.product, "100", "10")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الشحنة")

        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
