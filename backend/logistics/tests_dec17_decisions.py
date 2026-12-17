"""قرارا مراجعة ١٦ ديسمبر في النقل: بند ٤٢ (ربح البوليصة) وبند ٤٣ (أساس التقارير).

بند ٤٢: المصروف الذي يتحمله صاحب العربية ودفعه هو بنفسه تخفيض تكلفة الرحلة
لا خصم مستحق فقط. الدليل: لا يخرج من خزينتنا ولا يدخل مستحقه، فالتكلفة
الصافية هي ما ندفعه له فعلًا، وربح البوليصة = ربح الدفتر من لحظة التسليم.
قبل هذا القرار كان المستند يقول 1,000 والدفتر 1,500 بعد التسوية.

بند ٤٣: جدول الرحلات يجمع كل مصروفات الرحلة (تكلفة الرحلة)، والإجماليات
وجدول العربيات يجمعان مصروفات الفترة (تكلفة الفترة). الأساسان يقيسان
سؤالين مختلفين، فلا يُوحّدان — يُوثّق الفرق صريحًا في التقرير.
"""

import datetime
from decimal import Decimal

from accounting.services import accounting_settings, get_account

from .models import Trip
from .services import trip_profitability_report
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
        self.assertEqual(resp.data["net_paid"], "8500.00")
        self.assertEqual(resp.data["owner_extras_total"], "500.00")
        # لا تخفيض تكلفة ثانٍ في التسوية ولا إيراد وهمي: ربح الدفتر 1,500.
        self.assertEqual(self.gl("6100"), Decimal("8500.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        profit = Decimal("10000.00") - self.gl("6100")
        self.assertEqual(profit, Decimal(delivered["profit_amount"]))


class TripReportBasesTests(LogisticsBase):
    def test_trip_basis_and_period_basis_are_separate_and_reconciled(self):
        """سيناريو التقرير: رحلة يناير ومصروفها في فبراير."""
        settings_row = accounting_settings(self.company)
        settings_row.trip_expense_account = get_account(self.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        # الرحلة في الشهر الماضي ومصروفها اليوم: مصروف الرحلة خارج فترتها،
        # وهو بالضبط الفرق بين أساس الرحلة وأساس الفترة.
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
        next_month_day = self.today
        resp = self.client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": trip.pk,
                "kind": "FUEL",
                "amount": "3000",
                "expense_date": str(next_month_day),
                "payment_source": "TREASURY",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        month_start = trip_day.replace(day=1)
        month_end = (month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        report = trip_profitability_report(self.company, date_from=month_start, date_to=month_end)

        # ربح الرحلة: كل مصروفاتها ولو خارج الفترة.
        self.assertEqual(report["by_trip"][0]["expenses_total"], "3000.00")
        self.assertEqual(report["by_trip"][0]["profit"], "7000.00")
        # ربح الفترة: مصروفات الفترة وحدها، والإجماليات = مجموع العربيات.
        self.assertEqual(report["totals"]["expenses_total"], "0.00")
        self.assertEqual(report["totals"]["profit"], "10000.00")
        self.assertEqual(
            Decimal(report["totals"]["expenses_total"]),
            sum(Decimal(row["expenses_total"]) for row in report["by_vehicle"]),
        )
        # الفرق موثق ومحسوب، لا متروك للقارئ.
        self.assertEqual(report["basis"], "two-bases")
        self.assertIn("تكلفة الرحلة كاملة", report["basis_note"])
        self.assertEqual(report["reconciliation"]["trip_basis_expenses"], "3000.00")
        self.assertEqual(report["reconciliation"]["period_basis_expenses"], "0.00")
        self.assertEqual(report["reconciliation"]["difference"], "-3000.00")
        self.assertEqual(report["reconciliation"]["expenses_outside_period"], 1)
