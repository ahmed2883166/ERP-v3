"""ربحية الشحنة: تصنيف بنود التكلفة + قصّ التقرير بفترة (بند ٢٣٦).

الجزءان الباقيان من البند بعد إصلاح تكلفة المرتجع ونطاق الفرع:

١) **تصنيف الإضافات** — بنود التكلفة (شحن/تأمين/رسوم/ميناء/نقل داخلي/أخرى)
   لها تصنيف على المستند، لكن `shipment_profitability` كان يعرض مجموعها
   رقمًا واحدًا (`costs_total`) بلا تفصيل، فلا يُقرأ من أين جاءت الزيادة.
   التفصيل الجديد `costs_by_kind` يخصّ بنود التكلفة وحدها، ومجموعه يساوي
   `costs_total` بالقرش، والرسم الجمركي يبقى في `customs_duty` فلا يُحسب
   مرتين.

٢) **قطع التقرير بفترة** — `profitability_report` كان بلا مدة، فيعطي ربحية
   كل شحنات الشركة من أول يوم في رقم واحد. الفترة الآن تُقصّ على
   `shipping_date` — نفس حقل قائمة الشحنات — وبلا فترة النتيجة كما كانت.
   والفترة المعكوسة أو التاريخ غير الصحيح يُرفضان 400 لا يُتجاهلان.
"""

import datetime
from decimal import Decimal

from core.models import Branch
from rest_framework.test import APIClient

from .models import CustomsDeclaration, Shipment, ShipmentCost, ShipmentLine
from .services import profitability_report, shipment_profitability
from .tests import TradeBase


class CostKindBreakdownTests(TradeBase):
    def _shipment(self, reference="شحنة تصنيف", shipping_date=datetime.date(2026, 12, 5)):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference=reference,
            shipping_date=shipping_date,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=shipment, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        return shipment

    def test_additions_are_reported_by_their_own_kind(self):
        shipment = self._shipment()
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("500"))
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.INSURANCE, amount=Decimal("200"))
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.PORT, amount=Decimal("300"))
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.INLAND, amount=Decimal("100"))

        row = shipment_profitability(shipment)
        self.assertEqual(row["costs_total"], "1100.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.FREIGHT], "500.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.INSURANCE], "200.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.PORT], "300.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.INLAND], "100.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.CUSTOMS], "0.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.OTHER], "0.00")

    def test_breakdown_sums_to_costs_total_for_every_kind(self):
        shipment = self._shipment()
        amounts = {
            ShipmentCost.Kind.FREIGHT: "123.45",
            ShipmentCost.Kind.INSURANCE: "0.55",
            ShipmentCost.Kind.CUSTOMS: "10.00",
            ShipmentCost.Kind.PORT: "7.07",
            ShipmentCost.Kind.INLAND: "33.33",
            ShipmentCost.Kind.OTHER: "9.99",
        }
        for kind, amount in amounts.items():
            ShipmentCost.objects.create(shipment=shipment, kind=kind, amount=Decimal(amount))

        row = shipment_profitability(shipment)
        total = sum(Decimal(value) for value in row["costs_by_kind"].values())
        self.assertEqual(total, Decimal(row["costs_total"]))

    def test_shipment_without_additions_reports_zero_breakdown(self):
        shipment = self._shipment()
        row = shipment_profitability(shipment)
        self.assertEqual(row["costs_total"], "0.00")
        self.assertEqual(set(row["costs_by_kind"]), {kind.value for kind in ShipmentCost.Kind})
        self.assertTrue(all(Decimal(value) == 0 for value in row["costs_by_kind"].values()))

    def test_customs_duty_stays_outside_the_additions_breakdown(self):
        """الرسم الجمركي ليس بند تكلفة: له حقله، ولا يدخل التفصيل فيُحسب مرتين."""
        shipment = self._shipment()
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.INSURANCE, amount=Decimal("300"))
        CustomsDeclaration.objects.create(shipment=shipment, duty_amount=Decimal("700"))

        row = shipment_profitability(shipment)
        self.assertEqual(row["costs_total"], "300.00")
        self.assertEqual(sum(Decimal(value) for value in row["costs_by_kind"].values()), Decimal("300.00"))
        self.assertEqual(row["customs_duty"], "700.00")
        self.assertEqual(row["costs_by_kind"][ShipmentCost.Kind.CUSTOMS], "0.00")


class ReportPeriodCutTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.old = self._shipment("شحنة نوفمبر", datetime.date(2026, 11, 20))
        self.inside = self._shipment("شحنة ديسمبر", datetime.date(2026, 12, 10))
        self.undated = self._shipment("شحنة بلا تاريخ شحن", None)

    def _shipment(self, reference, shipping_date):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference=reference,
            shipping_date=shipping_date,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=shipment, product=self.product, quantity=Decimal("5"), unit_price=Decimal("10")
        )
        return shipment

    def _ids(self, rows):
        return [row["shipment"] for row in rows]

    def test_no_period_keeps_every_shipment_like_before(self):
        rows = profitability_report(self.company)
        self.assertEqual(set(self._ids(rows)), {self.old.pk, self.inside.pk, self.undated.pk})

    def test_period_cuts_the_report_on_shipping_date(self):
        rows = profitability_report(
            self.company, date_from=datetime.date(2026, 12, 1), date_to=datetime.date(2026, 12, 31)
        )
        self.assertEqual(self._ids(rows), [self.inside.pk])

    def test_open_ended_period_filters_only_one_side(self):
        from_rows = profitability_report(self.company, date_from=datetime.date(2026, 12, 1))
        self.assertEqual(self._ids(from_rows), [self.inside.pk])
        to_rows = profitability_report(self.company, date_to=datetime.date(2026, 11, 30))
        self.assertEqual(self._ids(to_rows), [self.old.pk])

    def test_shipment_without_shipping_date_has_no_place_in_a_period(self):
        """بلا تاريخ شحن لا تُوضع الشحنة في مدة — تُسقط، ومعلن في وصف الدالة."""
        rows = profitability_report(
            self.company, date_from=datetime.date(2026, 1, 1), date_to=datetime.date(2026, 12, 31)
        )
        self.assertNotIn(self.undated.pk, self._ids(rows))

    def test_reversed_period_is_refused_not_silently_empty(self):
        with self.assertRaisesMessage(ValueError, "معكوسة"):
            profitability_report(
                self.company, date_from=datetime.date(2026, 12, 31), date_to=datetime.date(2026, 12, 1)
            )


class ReportPeriodApiTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.november = self._shipment("شحنة نوفمبر", datetime.date(2026, 11, 20))
        self.december = self._shipment("شحنة ديسمبر", datetime.date(2026, 12, 10))

    def _shipment(self, reference, shipping_date):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference=reference,
            shipping_date=shipping_date,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=shipment, product=self.product, quantity=Decimal("5"), unit_price=Decimal("10")
        )
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("40"))
        return shipment

    def test_endpoint_returns_kind_breakdown_and_honours_the_period(self):
        response = self.client.get("/api/foreigntrade/profitability/?date_from=2026-12-01&date_to=2026-12-31")
        self.assertEqual(response.status_code, 200, response.content[:400])
        rows = response.json()["rows"]
        self.assertEqual([row["shipment"] for row in rows], [self.december.pk])
        self.assertEqual(rows[0]["costs_by_kind"][ShipmentCost.Kind.FREIGHT], "40.00")
        self.assertEqual(rows[0]["costs_total"], "40.00")

    def test_endpoint_without_period_returns_every_shipment(self):
        response = self.client.get("/api/foreigntrade/profitability/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        body = response.json()
        self.assertEqual({row["shipment"] for row in body["rows"]}, {self.november.pk, self.december.pk})
        self.assertEqual(body["included_count"], 2)
        # بلا فترة لا شيء يُسقط: الشحنة بلا تاريخ شحن داخلة.
        self.assertEqual(body["excluded_without_shipping_date"], 0)

    def test_endpoint_refuses_a_reversed_period(self):
        response = self.client.get("/api/foreigntrade/profitability/?date_from=2026-12-31&date_to=2026-12-01")
        self.assertEqual(response.status_code, 400, response.content[:400])
        self.assertIn("معكوسة", response.json()["detail"])

    def test_endpoint_refuses_an_invalid_date(self):
        response = self.client.get("/api/foreigntrade/profitability/?date_from=2026-13-45")
        self.assertEqual(response.status_code, 400, response.content[:400])
        self.assertIn("date_from", response.json())

    def test_undated_shipment_inside_the_period_is_declared_in_the_output(self):
        """الشحنة اللي بتتسقط بسبب تاريخ شحن فاضي لازم تبان في مخرج التقرير."""
        undated = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة بلا تاريخ",
            shipping_date=None,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=undated, product=self.product, quantity=Decimal("5"), unit_price=Decimal("10")
        )
        body = self.client.get("/api/foreigntrade/profitability/?date_from=2026-12-01&date_to=2026-12-31").json()
        self.assertEqual(body["included_count"], 1)
        self.assertEqual(body["excluded_without_shipping_date"], 1)
        self.assertNotIn(undated.pk, [row["shipment"] for row in body["rows"]])

    def test_undated_shipment_in_another_branch_is_not_counted_as_excluded(self):
        """العدّاد بنفس نطاق التقرير: شحنة فرع تاني مش داخلة نطاقه أصلًا."""
        other_branch = Branch.objects.create(company=self.company, name="فرع تالت")
        Shipment.objects.create(
            company=self.company,
            branch=other_branch,
            supplier=self.supplier,
            reference="شحنة بلا تاريخ في فرع تاني",
            shipping_date=None,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        body = self.client.get("/api/foreigntrade/profitability/?date_from=2026-12-01&date_to=2026-12-31").json()
        self.assertEqual(body["excluded_without_shipping_date"], 0)

    def test_no_period_reports_zero_excluded(self):
        Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة بلا تاريخ بلا فترة",
            shipping_date=None,
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        body = self.client.get("/api/foreigntrade/profitability/").json()
        self.assertEqual(body["excluded_without_shipping_date"], 0)
        self.assertEqual(body["included_count"], len(body["rows"]))
