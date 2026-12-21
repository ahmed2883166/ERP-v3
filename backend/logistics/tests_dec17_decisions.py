"""قرارا مراجعة ١٦ ديسمبر في النقل: بند ٤٢ (ربح البوليصة) وبند ٤٣ (أساس التقارير).

بند ٤٢: المصروف الذي يتحمله صاحب العربية ودفعه هو بنفسه تخفيض تكلفة الرحلة
لا خصم مستحق فقط. الدليل: لا يخرج من خزينتنا ولا يدخل مستحقه، فالتكلفة
الصافية هي ما ندفعه له فعلًا، وربح البوليصة = ربح الدفتر من لحظة التسليم.
قبل هذا القرار كان المستند يقول 1,000 والدفتر 1,500 بعد التسوية.

بند ٤٣: الأساس واحد — الفترة — في جدول الرحلات وجدول العربيات والإجماليات،
فمجموع أحدهما يساوي الآخر لنفس الفترة، ومصروف الفترة لا يسقط من أي جدول.
"""

import datetime
from decimal import Decimal

from accounting.services import accounting_settings, get_account

from .models import Trip
from .services import money, trip_profitability_report
from .tests import LogisticsBase


class OwnerBorneChargeMatchesLedgerTests(LogisticsBase):
    def test_owner_paid_charge_reduces_trip_cost_from_delivery(self):
        """سيناريو التقرير: شركة 10,000 / صاحب عربية 9,000 / إضافة 500 دفعها هو."""
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(
            wb["id"],
            amount="500",
            bearer="OWNER",
            paid_by="OWNER",
            reimburse_to="NONE",
            description="ميزان دفعه صاحب العربية",
        )
        delivered = self.deliver(wb["id"])
        # ربح المستند = 10,000 − (9,000 − 500) = 1,500، لا 1,000.
        self.assertEqual(delivered["profit_amount"], "1500.00")
        # والتكلفة والالتزام بالصافي من التسليم: ما ندفعه له فعلًا.
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        self.assertEqual(self.gl("2000"), Decimal("-8500.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))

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
        self.assertEqual(resp.data["net_paid"], "8410.00")  # 8500 − خصم منبع ١٪ على 9000 = 90
        self.assertEqual(resp.data["owner_extras_total"], "500.00")
        # لا تخفيض تكلفة ثانٍ في التسوية ولا إيراد وهمي: ربح الدفتر 1,500.
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        profit = Decimal("10000.00") - self.gl("6100")
        self.assertEqual(profit, Decimal(delivered["profit_amount"]))


class WaybillProfitMatchesLedgerTests(LogisticsBase):
    """قرار ٣/٨: الربح المعروض = صافي الدفتر بعد الإضافة والتسوية."""

    def _settle(self, waybill_id):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _ledger_profit(self):
        return money(-self.gl("4010") - self.gl("6100"))

    def test_owner_paid_addition_matches_ledger_at_delivery_and_settlement(self):
        """سيناريو التقرير: 10,000 / 9,000 وإضافة 500 دفعها صاحب العربية."""
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(wb["id"], amount="500", bearer="OWNER", paid_by="OWNER", reimburse_to="NONE")
        delivered = self.deliver(wb["id"])
        self.assertEqual(delivered["profit_amount"], "1500.00")
        self.assertEqual(self._ledger_profit(), Decimal("1500.00"))
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        self.assertEqual(self.gl("2000"), Decimal("-8500.00"))
        settlement = self._settle(wb["id"])
        self.assertEqual(settlement["net_paid"], "8410.00")  # 8500 − خصم منبع ١٪ على 9000 = 90
        self.assertEqual(self._ledger_profit(), Decimal("1500.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))

    def test_addition_we_paid_matches_ledger_after_settlement(self):
        """إضافة على صاحب العربية دفعناها نحن: المستند = صافي الدفتر بعد التسوية."""
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.add_addition(wb["id"], amount="500", bearer="OWNER", paid_by="USER", reimburse_to="NONE")
        delivered = self.deliver(wb["id"], treasury_account=self.treasury.pk)
        settlement = self._settle(wb["id"])
        self.assertEqual(settlement["net_paid"], "8410.00")  # 8500 − خصم منبع ١٪ على 9000 = 90
        self.assertEqual(Decimal(delivered["profit_amount"]), self._ledger_profit())
        self.assertEqual(self._ledger_profit(), Decimal("1000.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))


class TripReportPeriodBasisTests(LogisticsBase):
    """قرار ٣/٩: أساس واحد — الفترة — للرحلات والعربيات، والمجاميع تتطابق."""

    def _setup_accounts(self):
        settings_row = accounting_settings(self.company)
        settings_row.trip_expense_account = get_account(self.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])

    def _month_bounds(self, day):
        start = day.replace(day=1)
        end = (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        return start, end

    def _trip_with_expense(self):
        self._setup_accounts()
        trip_day = self.today - datetime.timedelta(days=40)
        trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle_id=self.vehicle["id"],
            driver_id=self.driver["id"],
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=trip_day,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("10000"),
            distance_km=Decimal("500"),
        )
        resp = self.client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": trip.pk,
                "kind": "FUEL",
                "amount": "3000",
                "expense_date": str(self.today),
                "payment_source": "TREASURY",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return trip

    def _assert_tables_match(self, report):
        trip_expenses = sum((Decimal(row["expenses_total"]) for row in report["by_trip"]), Decimal("0"))
        trip_revenue = sum((Decimal(row["revenue"]) for row in report["by_trip"]), Decimal("0"))
        vehicle_expenses = sum((Decimal(row["expenses_total"]) for row in report["by_vehicle"]), Decimal("0"))
        vehicle_revenue = sum((Decimal(row["revenue"]) for row in report["by_vehicle"]), Decimal("0"))
        self.assertEqual(trip_expenses, Decimal(report["totals"]["expenses_total"]))
        self.assertEqual(vehicle_expenses, Decimal(report["totals"]["expenses_total"]))
        self.assertEqual(trip_revenue, Decimal(report["totals"]["revenue"]))
        self.assertEqual(vehicle_revenue, Decimal(report["totals"]["revenue"]))
        self.assertEqual(trip_expenses, vehicle_expenses)
        self.assertEqual(trip_revenue, vehicle_revenue)

    def test_expense_in_period_for_a_trip_outside_it_counts_in_both_tables(self):
        trip = self._trip_with_expense()
        start, end = self._month_bounds(self.today)
        report = trip_profitability_report(self.company, date_from=start, date_to=end)
        row = next(r for r in report["by_trip"] if r["id"] == trip.pk)
        # الرحلة خارج الفترة: إيرادها في فترتها، ومصروفها الواقع في هذه
        # الفترة يظهر بتكلفته كاملة، فلا يسقط من التقرير.
        self.assertFalse(row["in_period"])
        self.assertEqual(row["revenue"], "0.00")
        self.assertEqual(row["expenses_total"], "3000.00")
        self.assertEqual(row["trip_revenue_document"], "10000.00")
        self.assertEqual(report["totals"]["revenue"], "0.00")
        self.assertEqual(report["totals"]["expenses_total"], "3000.00")
        self.assertEqual(report["basis"], "period")
        self._assert_tables_match(report)

    def test_expense_outside_the_trip_period_is_excluded_from_both_tables(self):
        trip = self._trip_with_expense()
        start, end = self._month_bounds(trip.trip_date)
        report = trip_profitability_report(self.company, date_from=start, date_to=end)
        row = next(r for r in report["by_trip"] if r["id"] == trip.pk)
        self.assertTrue(row["in_period"])
        self.assertEqual(row["revenue"], "10000.00")
        self.assertEqual(row["expenses_total"], "0.00")
        self.assertEqual(report["totals"]["revenue"], "10000.00")
        self.assertEqual(report["totals"]["expenses_total"], "0.00")
        self._assert_tables_match(report)
