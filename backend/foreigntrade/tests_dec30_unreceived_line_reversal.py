"""عكس استلام شحنة فيها بند مسجَّل بلا استلام (صفر) — لا يُصرف من رصيد الصنف.

قبل الإصلاح كان ``line_received = money(line.received_quantity or 0) or money(line.quantity)``:
بند مستلَمه المسجَّل صفر يُعكس بكامل كميته في الشحنة رغم أن بضاعته لم تدخل
المخزن. الأثر يتبع طريقة تقييم الصنف:

- FIFO: العكس يفشل برسالة طبقات مضللة («طبقات المستند الأصلي لم تعد تكفي»)
  لأن طبقات الشحنة لهذا البند غير موجودة أصلًا.
- STD: لا حارس طبقات في مسار الصرف، فيُصرف من رصيد الصنف الداخل من شحنة
  أخرى — كمية غلط تخرج من المخزون بلا مستند.

الإصلاح: العكس يصرف بقدر المستلَم المسجَّل لكل بند وحده، والبند المسجَّل صفر
يُعدّى بلا صرف. شحنة قديمة استُلمت قبل تتبع المستلَم لكل بند (كل بنودها صفر
وقيد استلامها قائم) تبقى تُعكس بكامل كمياتها.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import Shipment, ShipmentLine
from foreigntrade.services import receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase, _balances, stock_value
from audit.models import AuditLog
from retail.costing import receive_stock
from retail.models import Product, Stock


class UnreceivedLineReversalTests(TradeBase):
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

    def _shipment(self, lines):
        """شحنة ببنود (صنف، كمية) — بنفس حقول ``make_shipment``."""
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
        for product, quantity in lines:
            ShipmentLine.objects.create(
                shipment=shipment,
                product=product,
                quantity=Decimal(quantity),
                unit_price=Decimal("10"),
            )
        return shipment

    def _stock_entered_from_another_shipment(self, quantity="40"):
        """رصيد الصنف ب من شحنة أخرى: ٤٠ × ١٠ دولار × ٥٠ = ٢٠٬٠٠٠ جنيه."""
        other = self._shipment([(self.product_b, quantity)])
        receive_shipment(other.pk, company=self.company, actor=self.admin)
        return other

    def _received_shipment_with_unreceived_line(self):
        """شحنة استُلم بندها أ، وبند ب مسجَّل صفر (بيانات مستوردة/غير متسقة).

        البند ب يُضاف بعد الاستلام مباشرة على الموديل — نفس ما تتركه بيانات
        قديمة أو استيراد أو تعديل يدوي: بند قائم في مستند مستلم ولم تدخل
        بضاعته المخزن.
        """
        shipment = self._shipment([(self.product, "100")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product_b,
            quantity=Decimal("30"),
            unit_price=Decimal("10"),
        )
        return shipment

    def test_fifo_unreceived_line_does_not_break_the_reversal(self):
        # 100 × 10 × 50 = 50,000 جنيه للصنف أ.
        self._stock_entered_from_another_shipment()
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("20000.00"))
        shipment = self._received_shipment_with_unreceived_line()

        shipment = reverse_shipment_receipt(
            shipment.pk, company=self.company, actor=self.admin, reason="بيانات غير متسقة"
        )

        shipment.refresh_from_db()
        self.assertIsNone(shipment.received_at)
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED)
        # المستلَم فعلًا (أ) خرج، والبند المسجَّل صفر لم يُصرف منه شيء.
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("20000.00"))
        # ذمة شحنة الصنف ب الأخرى (٢٠٬٠٠٠) باقية كما هي — عُكس قيد شحنة أ وحده.
        self.assertEqual(_balances(self.company, "2000"), Decimal("-20000.00"))
        # سجل التدقيق يقول أي بند عُدّى بلا صرف، فلا يُقرأ العكس كأنه نسي بندًا.
        audit = AuditLog.objects.filter(
            company=self.company,
            resource_type="trade_shipment",
            action="reverse",
            object_id=shipment.pk,
        ).latest("id")
        self.assertEqual(audit.details["unreceived_lines"], [self.product_b.pk])
        self.assertEqual(audit.details["lines"], [{"product": self.product.pk, "quantity": "100.000"}])

    def test_std_unreceived_line_is_not_drawn_from_other_stock(self):
        # STD: مسار الصرف لا يمرّ على طبقات المستند، فبلا الحارس تُصرف كمية
        # البند (٣٠) من رصيد الصنف الداخل من شحنة أخرى بلا أي مستند.
        self.product_b.cost_method = "STD"
        self.product_b.standard_cost = Decimal("400")
        self.product_b.save(update_fields=["cost_method", "standard_cost"])
        self._stock_entered_from_another_shipment()
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("16000.00"))
        shipment = self._received_shipment_with_unreceived_line()

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="بيانات غير متسقة")

        # ٤٠ وحدة × ٤٠٠ معياري — كما هي، لا ١٠ وحدات.
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("16000.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))

    def test_negative_recorded_quantity_is_refused(self):
        shipment = self._shipment([(self.product, "100")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        ShipmentLine.objects.filter(shipment=shipment).update(received_quantity=Decimal("-5"))
        shipment.refresh_from_db()

        with self.assertRaisesMessage(ValueError, "سالب"):
            reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50000.00"))

    def test_recorded_quantity_above_the_line_quantity_is_refused(self):
        shipment = self._shipment([(self.product, "100")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        ShipmentLine.objects.filter(shipment=shipment).update(received_quantity=Decimal("150"))
        shipment.refresh_from_db()

        with self.assertRaisesMessage(ValueError, "أكبر من كميته"):
            reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50000.00"))

    def test_legacy_receipt_without_recorded_quantities_still_reverses_in_full(self):
        # شحنة قديمة: قيد الاستلام قائم والمستلَم لكل بند لم يكن يُسجَّل (صفر).
        shipment = self._shipment([(self.product, "100")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        ShipmentLine.objects.filter(shipment=shipment).update(received_quantity=Decimal("0"))
        shipment.refresh_from_db()

        shipment = reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الشحنة")

        shipment.refresh_from_db()
        self.assertIsNone(shipment.received_at)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

    def test_recorded_received_quantities_are_reversed_exactly(self):
        # الحالة السليمة لا تتغير: كل بند يُعكس بمستلَمه المسجَّل وحده.
        shipment = self._shipment([(self.product, "100"), (self.product_b, "40")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("20000.00"))

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الشحنة")

        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

    def test_fractional_recorded_quantity_is_not_rounded_away(self):
        # الكميات مسموح فيها ٠٫٠٠١، وتقريب المستلَم للقرش كان يقرأ ٠٫٠٠٤
        # صفرًا فيتخطّى البند ويترك بضاعته في المخزون بعد العكس. الرصيد
        # والطبقة مبنيان مباشرةً هنا لأن مسار الاستلام نفسه يقرّب كميات
        # البنود دون القرش (موضع منفصل يحتاج باتشه).
        shipment = self._shipment([(self.product, "100")])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        fractional_line = ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product_b,
            quantity=Decimal("0.004"),
            unit_price=Decimal("10"),
        )
        ShipmentLine.objects.filter(pk=fractional_line.pk).update(received_quantity=Decimal("0.004"))
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product_b,
            quantity=Decimal("0.004"),
            unit_cost=Decimal("500"),
            source_type="foreigntrade_shipment",
            source_id=str(shipment.pk),
        )

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الشحنة")

        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product_b)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock_value(self.company, self.branch, self.product_b), Decimal("0.00"))
