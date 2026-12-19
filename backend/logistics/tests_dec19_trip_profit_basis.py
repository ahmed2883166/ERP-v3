"""أساس ربحية الرحلات: الرحلة الملغاة لا تدخل، والمصروفات تطابق الدفتر.

قرار ١٩ ديسمبر ٢٠٢٦:
- الرحلة الملغاة لا إيراد لها ولا تدخل التقرير: لا خدمة نُفذت ولا فاتورة،
  وبقاؤها كان يضيف إيرادًا لم يُكسب. مصروفاتها لا تكون مرحّلة أصلًا لأن
  الإلغاء يشترط عكسها أولًا.
- إيراد الرحلة رقم إداري على مستندها (الفاتورة من المبيعات)، والمصروفات
  وحدها من الدفتر — فيُعلن التقرير أساسه صراحةً، ويطابق مجموع المصروفات
  حركة حسابات المصروف في قيود مصروفات الرحلات لنفس الفترة.
"""

import datetime
from decimal import Decimal

from accounting.services import accounting_settings, get_account
from partners.models import Customer

from .models import Driver, Trip, Vehicle
from .services import trip_profitability_report
from .tests import LogisticsBase


class TripProfitabilityBasisTests(LogisticsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        settings_row = accounting_settings(cls.company)
        settings_row.trip_expense_account = get_account(cls.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])

    def make_trip(self, *, status=Trip.Status.COMPLETED, revenue="5000"):
        return Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=Vehicle.objects.get(pk=self.vehicle["id"]),
            driver=Driver.objects.get(pk=self.driver["id"]),
            customer=Customer.objects.create(company=self.company, name="عميل رحلة"),
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=self.today,
            status=status,
            revenue=Decimal(revenue),
            distance_km=Decimal("400"),
        )

    def expense(self, trip, amount="1000"):
        resp = self.client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": trip.pk,
                "kind": "FUEL",
                "amount": amount,
                "expense_date": str(self.today),
                "payment_source": "TREASURY",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_cancelled_trip_does_not_add_revenue(self):
        self.make_trip(status=Trip.Status.COMPLETED, revenue="5000")
        self.make_trip(status=Trip.Status.CANCELLED, revenue="7000")

        report = trip_profitability_report(self.company)
        self.assertEqual(report["totals"]["trips"], 1)
        self.assertEqual(Decimal(report["totals"]["revenue"]), Decimal("5000"))
        self.assertEqual([row["status"] for row in report["by_trip"]], [Trip.Status.COMPLETED])

    def test_expenses_reconcile_to_the_ledger(self):
        trip = self.make_trip()
        self.expense(trip, amount="1500")
        self.expense(trip, amount="500")

        report = trip_profitability_report(self.company)
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), Decimal("2000"))
        self.assertEqual(Decimal(report["totals"]["ledger_expenses"]), Decimal("2000"))
        self.assertEqual(Decimal(report["totals"]["ledger_difference"]), Decimal("0"))
        # الدفتر يحمل نفس التكلفة على حساب المصروف المربوط.
        self.assertEqual(self.gl("6100"), Decimal("2000.00"))

    def test_reversed_expense_leaves_no_difference(self):
        trip = self.make_trip()
        expense = self.expense(trip, amount="1500")
        self.expense(trip, amount="500")
        resp = self.client.post(f"/api/logistics/trip-expenses/{expense['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        report = trip_profitability_report(self.company)
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), Decimal("500"))
        self.assertEqual(Decimal(report["totals"]["ledger_expenses"]), Decimal("500"))
        self.assertEqual(Decimal(report["totals"]["ledger_difference"]), Decimal("0"))

    def test_period_filter_applies_to_the_ledger_reconciliation(self):
        trip = self.make_trip()
        self.expense(trip, amount="1000")
        later = self.today + datetime.timedelta(days=40)
        report = trip_profitability_report(self.company, date_from=later)
        self.assertEqual(Decimal(report["totals"]["ledger_expenses"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["expenses_total"]), Decimal("0"))

    def test_report_declares_its_bases(self):
        self.make_trip()
        report = trip_profitability_report(self.company)
        self.assertEqual(report["revenue_basis"], "document")
        self.assertEqual(report["expenses_basis"], "ledger")
        self.assertIn("إداري", report["revenue_note"])
