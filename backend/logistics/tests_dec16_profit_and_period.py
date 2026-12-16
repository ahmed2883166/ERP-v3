"""بندان من تقرير ١٦ ديسمبر — القسم ٣ (الأنشطة).

٣/٨ ربح البوليصة: الدفتر هو المرجع. الإضافة على صاحب العربية تُخصم من
مستحقه في التسوية وتُخفّض بها التكلفة في الدفتر، فربح البوليصة المعروض
يجب أن يطابق صافي القيد بعد الإضافة والتسوية (كان يُسقطها فيقل عنه).

٣/٩ ربحية الرحلات مقابل ربحية العربيات: أساس واحد — الفترة. جدول الرحلات
كان يجمع كل مصروفات الرحلة حتى لو وقعت خارج الفترة، فمجموع الجدولين كان
يختلف لنفس الفترة.
"""

import calendar
import datetime
from decimal import Decimal

from partners.models import Customer

from .models import Trip
from .services import trip_profitability_report
from .tests import LogisticsBase
from .tests_trip_expenses import TripExpenseBase


class WaybillProfitMatchesLedgerTests(LogisticsBase):
    def test_owner_extra_enters_profit_and_matches_ledger_after_settlement(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(
            wb["id"],
            amount="500",
            bearer="OWNER",
            paid_by="OWNER",
            reimburse_to="NONE",
            description="ميزان على صاحب العربية",
        )
        delivered = self.deliver(wb["id"])
        # مستحق صاحب العربية وإجمالي الشركة لا يتغيران، والربح يرتفع بالإضافة.
        self.assertEqual(delivered["owner_gross"], "9000.00")
        self.assertEqual(delivered["grand_total"], "10000.00")
        self.assertEqual(delivered["profit_amount"], "1500.00")
        # قبل التسوية: التكلفة المسجلة 9000 كاملة، والربح في الدفتر 1000 مؤقتًا.
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))

        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["net_paid"], "8500.00")
        self.assertEqual(resp.data["owner_extras_total"], "500.00")
        # الدفتر بعد التسوية: إيراد 10000، تكلفة 8500 → ربح 1500.
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        ledger_profit = -self.gl("4010") - self.gl("6100")
        self.assertEqual(ledger_profit, Decimal("1500.00"))

        resp = self.client.get(f"/api/logistics/waybills/{wb['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["profit_amount"], "1500.00")
        self.assertEqual(Decimal(resp.data["profit_amount"]), ledger_profit)

    def test_profit_without_owner_extra_is_unchanged(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(wb["id"], amount="300", bearer="CLIENT")
        delivered = self.deliver(wb["id"])
        self.assertEqual(delivered["grand_total"], "10300.00")
        self.assertEqual(delivered["profit_amount"], "1000.00")


class TripVehicleProfitabilityReconciliationTests(TripExpenseBase):
    def test_trip_and_vehicle_totals_match_for_the_same_period(self):
        month_start = self.today.replace(day=1)
        month_end = month_start.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        next_month_day = month_start + datetime.timedelta(days=32)
        previous_month_day = month_start - datetime.timedelta(days=1)
        customer = Customer.objects.create(company=self.company, name="عميل رحلات الفترة")

        # رحلة داخل الفترة ومصروفها في الشهر التالي.
        trip_next_month_expense = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=self.vehicle_obj,
            driver=self.driver_obj,
            customer=customer,
            origin="طنطا",
            destination="القاهرة",
            trip_date=self.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("5000"),
            distance_km=Decimal("200"),
        )
        self.create_expense(trip=trip_next_month_expense.pk, amount="2000", expense_date=str(next_month_day))
        # رحلة الشهر الماضي ومصروفها في هذه الفترة.
        trip_previous_month = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=self.vehicle_obj,
            driver=self.driver_obj,
            customer=customer,
            origin="المنصورة",
            destination="طنطا",
            trip_date=previous_month_day,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("7000"),
            distance_km=Decimal("150"),
        )
        self.create_expense(trip=trip_previous_month.pk, amount="300", expense_date=str(self.today))
        # الرحلة الأولى في الفترة ومصروفها فيها.
        self.create_expense(amount="1000", kind="FUEL")

        report = trip_profitability_report(self.company, date_from=month_start, date_to=month_end)
        rows = {row["id"]: row for row in report["by_trip"]}
        self.assertEqual(Decimal(rows[self.trip.pk]["expenses_total"]), Decimal("1000"))
        self.assertEqual(Decimal(rows[self.trip.pk]["profit"]), Decimal("9000"))
        self.assertTrue(rows[self.trip.pk]["in_period"])
        # الرحلة التي مصروفها في الشهر التالي: إيرادها هنا ومصروفها هناك.
        self.assertEqual(Decimal(rows[trip_next_month_expense.pk]["expenses_total"]), Decimal("0"))
        self.assertEqual(Decimal(rows[trip_next_month_expense.pk]["profit"]), Decimal("5000"))
        # الرحلة السابقة تظهر بمصروفها الواقع في الفترة وبإيراد صفر.
        self.assertFalse(rows[trip_previous_month.pk]["in_period"])
        self.assertEqual(Decimal(rows[trip_previous_month.pk]["revenue"]), Decimal("0"))
        self.assertEqual(Decimal(rows[trip_previous_month.pk]["profit"]), Decimal("-300"))

        trips_profit = sum((Decimal(row["profit"]) for row in report["by_trip"]), Decimal("0"))
        vehicles_profit = sum((Decimal(row["profit"]) for row in report["by_vehicle"]), Decimal("0"))
        self.assertEqual(trips_profit, vehicles_profit)
        self.assertEqual(trips_profit, Decimal(report["totals"]["profit"]))
        self.assertEqual(trips_profit, Decimal("13700"))
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), Decimal("1300"))
