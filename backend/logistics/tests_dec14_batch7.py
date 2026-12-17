"""دفعة 14 ديسمبر — 7 (نقل): إجماليات ربحية الرحلات، وتعديل بوليصة مسلَّمة.

42. إجماليات التقرير كانت تُحسب من جدول الرحلات فقط، وصفوف العربيات تضم
    مصروفات الفترة كلها (حتى مصروف رحلة خارج الفترة) — فمجموع العربيات
    يزيد عن الإجماليات بفرق المصروف (1,000 في المراجعة).
44. بوليصة مسلَّمة كان تاريخ استلامها ووصف حمولتها وعدد قطعها (10 → 999)
    قابلة للتعديل بعد التسليم — الواقعة المسلَّمة (والفاتورة والمستخلص
    المبنيان عليها) تتغيّر بلا أثر عكسي. الدفعة 4 قفلت الحقول المالية
    فقط، فالبند قائم جزئيًا.
"""

import datetime
from decimal import Decimal

from accounting.services import accounting_settings, get_account
from partners.models import Customer

from .models import Trip
from .services import trip_profitability_report
from .tests import LogisticsBase


class TripProfitabilityTotalsTests(LogisticsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        settings_row = accounting_settings(cls.company)
        settings_row.trip_expense_account = get_account(cls.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])

    def test_totals_equal_sum_of_vehicle_rows(self):
        customer = Customer.objects.create(company=self.company, name="عميل الرحلات")
        from .models import Driver, Vehicle

        vehicle = Vehicle.objects.get(pk=self.vehicle["id"])
        driver = Driver.objects.get(pk=self.driver["id"])
        # رحلة داخل الفترة بلا مصروفات، ورحلة خارج الفترة عليها مصروف
        # مرحّل داخل الفترة (مصروف وقع فعلًا في الشهر).
        Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=vehicle,
            driver=driver,
            customer=customer,
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=self.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("5000"),
            distance_km=Decimal("400"),
        )
        old_trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=vehicle,
            driver=driver,
            customer=customer,
            origin="القاهرة",
            destination="أسوان",
            trip_date=self.today - datetime.timedelta(days=120),
            status=Trip.Status.COMPLETED,
            revenue=Decimal("9000"),
            distance_km=Decimal("900"),
        )
        resp = self.client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": old_trip.pk,
                "kind": "FUEL",
                "amount": "1000",
                "expense_date": str(self.today),
                "payment_source": "TREASURY",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        report = trip_profitability_report(self.company, date_from=self.today.replace(day=1), date_to=self.today)
        vehicle_expenses = sum((Decimal(row["expenses_total"]) for row in report["by_vehicle"]), Decimal("0"))
        vehicle_revenue = sum((Decimal(row["revenue"]) for row in report["by_vehicle"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), vehicle_expenses)
        self.assertEqual(Decimal(report["totals"]["revenue"]), vehicle_revenue)
        self.assertEqual(Decimal(report["totals"]["profit"]), vehicle_revenue - vehicle_expenses)
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), Decimal("1000"))


class DeliveredWaybillOperationalLockTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price()
        self.wb = self.waybill()
        self.deliver(self.wb["id"])

    def _patch(self, payload):
        return self.client.patch(f"/api/logistics/waybills/{self.wb['id']}/", payload, format="json")

    def test_pieces_cannot_change_after_delivery(self):
        resp = self._patch({"pieces": "999"})
        self.assertEqual(resp.status_code, 400, resp.content)
        from .models import Waybill

        self.assertEqual(Waybill.objects.get(pk=self.wb["id"]).pieces, Decimal("10"))

    def test_pickup_date_cannot_change_after_delivery(self):
        other = str(self.today - datetime.timedelta(days=5))
        resp = self._patch({"pickup_date": other})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_cargo_description_cannot_change_after_delivery(self):
        resp = self._patch({"cargo_description": "بضاعة أخرى"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_notes_still_editable_after_delivery(self):
        resp = self._patch({"notes": "وصلت متأخرة"})
        self.assertEqual(resp.status_code, 200, resp.content)
