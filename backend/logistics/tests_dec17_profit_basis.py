"""بندان ٤٢ و٤٣ من قرارات ١٧ ديسمبر.

٤٢: ربح البوليصة المعروض يمشي زي الدفتر — الإضافة على صاحب العربية تُخفّض
التكلفة في التسوية (دائن ٦١٠٠)، فتُزاد في الربح المعروض، ويطلع تقرير
المقارنة document vs ledger بفرق صفر بعد التسوية.

٤٣: الحساب لم يتغيّر — جدول الرحلات بمصاريف الرحلة كاملة وجدول العربيات
بمصاريف الفترة — لكن الأساسان صارا مسمّيين، ومعهما سطر مطابقة يوضّح الفرق
ومن أين جاء.
"""

import calendar
import datetime
from decimal import Decimal

from partners.models import Customer

from .models import Trip
from .services import trip_profitability_report
from .tests import LogisticsBase
from .tests_trip_expenses import TripExpenseBase


class WaybillProfitFollowsLedgerTests(LogisticsBase):
    def test_owner_extra_raises_profit_to_ledger_after_settlement(self):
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
        self.assertEqual(delivered["owner_gross"], "9000.00")
        self.assertEqual(delivered["grand_total"], "10000.00")
        self.assertEqual(delivered["profit_amount"], "1500.00")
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
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        self.assertEqual(-self.gl("4010") - self.gl("6100"), Decimal("1500.00"))
        resp = self.client.get(f"/api/logistics/waybills/{wb['id']}/")
        self.assertEqual(resp.data["profit_amount"], "1500.00")


class TripReportBasisLabelsTests(TripExpenseBase):
    def test_bases_are_named_and_reconciliation_explains_the_difference(self):
        month_start = self.today.replace(day=1)
        month_end = month_start.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        previous_month_day = month_start - datetime.timedelta(days=1)
        customer = Customer.objects.create(company=self.company, name="عميل الفترة")
        trip_b = Trip.objects.create(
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
        resp = self.create_expense(trip=trip_b.pk, amount="2000", expense_date=str(previous_month_day))
        self.assertEqual(resp.status_code, 201, resp.content)

        report = trip_profitability_report(self.company, date_from=month_start, date_to=month_end)
        self.assertEqual(report["by_trip_basis"], "كل مصاريف الرحلة — حتى ما وقع منها خارج الفترة")
        self.assertEqual(report["by_vehicle_basis"], "مصاريف الفترة وحدها — بتاريخ المصروف")
        row = next(row for row in report["by_trip"] if row["id"] == trip_b.pk)
        self.assertEqual(Decimal(row["expenses_total"]), Decimal("2000"))
        self.assertEqual(Decimal(row["profit"]), Decimal("3000"))
        vehicle_row = report["by_vehicle"][0]
        self.assertEqual(Decimal(vehicle_row["profit"]), Decimal("15000"))
        reconciliation = report["reconciliation"]
        self.assertEqual(Decimal(reconciliation["trips_profit"]), Decimal("13000"))
        self.assertEqual(Decimal(reconciliation["vehicles_profit"]), Decimal("15000"))
        self.assertEqual(Decimal(reconciliation["difference"]), Decimal("-2000"))
        self.assertIn("الفرق", reconciliation["note"])
