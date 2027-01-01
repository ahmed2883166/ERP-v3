"""مصروفات الرحلات وربحيتها وتنبيهات العربيات.

المطلوب: تسجيل مصروف رحلة (وقود/صيانة/إطارات/رسوم طريق/سائق/أخرى) بقيد
محاسبي من الخزينة أو على حساب المصروفات المستحقة، معكوسًا بلا أثر مزدوج،
وربحية لكل رحلة ولكل عربية في فترة، وتكلفة الكيلومتر، وتنبيهات انتهاء
رخصة/تأمين/صيانة دورية.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import accounting_settings, get_account
from alerts.services import collect_alerts
from attachments.models import ALLOWED_MODELS
from attachments.scoping import scope_for
from core.models import Branch, User
from partners.models import Customer
from permissions.services import assign_role
from rest_framework.test import APIClient
from treasury.models import TreasuryAccount

from .models import Driver, Trip, TripExpense, Vehicle
from .services import post_trip_expense, trip_profitability_report, vehicle_alerts
from .tests import LogisticsBase


class TripExpenseBase(LogisticsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        settings_row = accounting_settings(cls.company)
        settings_row.trip_expense_account = get_account(cls.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        cls.fuel_account = get_account(cls.company, "6100")
        cls.other_account = get_account(cls.company, "6000")
        cls.vehicle_obj = Vehicle.objects.get(pk=cls.vehicle["id"])
        cls.driver_obj = Driver.objects.get(pk=cls.driver["id"])
        cls.customer = Customer.objects.create(company=cls.company, name="عميل الرحلات")
        cls.trip = Trip.objects.create(
            company=cls.company,
            branch=cls.branch,
            vehicle=cls.vehicle_obj,
            driver=cls.driver_obj,
            customer=cls.customer,
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=cls.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("10000"),
            distance_km=Decimal("500"),
        )

    def create_expense(self, **overrides):
        payload = {
            "trip": self.trip.pk,
            "kind": "FUEL",
            "amount": "1200",
            "expense_date": str(self.today),
            "payment_source": "TREASURY",
            "treasury_account": self.treasury.pk,
        }
        payload.update(overrides)
        return self.client.post("/api/logistics/trip-expenses/", payload, format="json")

    def gl(self, code):
        account = get_account(self.company, code)
        lines = JournalLine.objects.filter(account=account)
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        return debit - credit

    def treasury_balance(self):
        self.treasury.refresh_from_db()
        return self.treasury.current_balance


class TripExpensePostingTests(TripExpenseBase):
    def test_fuel_expense_from_treasury_posts_balanced_journal(self):
        before = self.treasury_balance()
        gl_before = self.gl("1000")
        resp = self.create_expense(description="سولار محطة طنطا")
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = TripExpense.objects.get(pk=resp.data["id"])
        self.assertEqual(expense.status, TripExpense.Status.POSTED)
        self.assertEqual(expense.vehicle_id, self.vehicle_obj.pk)
        self.assertEqual(expense.branch_id, self.branch.pk)
        self.assertIsNotNone(expense.journal_entry_id)
        self.assertIsNotNone(expense.treasury_transaction_id)
        self.assertEqual(self.treasury_balance(), before - Decimal("1200"))
        self.assertEqual(self.gl("6100"), Decimal("1200.00"))
        self.assertEqual(self.gl("1000"), gl_before - Decimal("1200"))
        entry = expense.journal_entry
        self.assertEqual(sum(line.debit for line in entry.lines.all()), Decimal("1200.00"))
        self.assertEqual(sum(line.credit for line in entry.lines.all()), Decimal("1200.00"))
        self.assertEqual(entry.source_type, "trip_expense")

    def test_accrued_expense_credits_accrued_expenses_account(self):
        resp = self.create_expense(
            kind="MAINTENANCE",
            amount="800",
            payment_source="ACCRUED",
            treasury_account=None,
            account=self.other_account.pk,
            description="صيانة دفعها السائق",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = TripExpense.objects.get(pk=resp.data["id"])
        self.assertIsNone(expense.treasury_transaction_id)
        self.assertEqual(self.gl("6000"), Decimal("800.00"))
        self.assertEqual(self.gl("2120"), Decimal("-800.00"))
        self.assertEqual(self.treasury_balance(), Decimal("100000.00"))

    def test_missing_default_account_names_the_mapping(self):
        settings_row = accounting_settings(self.company)
        settings_row.trip_expense_account = None
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        resp = self.create_expense()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مصروفات الرحلات", str(resp.content, "utf-8"))
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_expense_account_must_be_expense_of_same_company(self):
        resp = self.create_expense(account=get_account(self.company, "1100").pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة أخرى")
        from accounting.services import seed_default_chart

        seed_default_chart(other_company)
        foreign = get_account(other_company, "6100")
        resp = self.create_expense(account=foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_amount_must_be_positive(self):
        resp = self.create_expense(amount="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_service_refuses_trip_of_another_company(self):
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة ثانية")
        from accounting.services import seed_default_chart

        seed_default_chart(other_company)
        with self.assertRaises(ValueError):
            post_trip_expense(
                company=other_company,
                branch=None,
                trip=self.trip,
                kind="FUEL",
                amount="100",
                expense_date=self.today,
                account=get_account(other_company, "6100"),
            )
        self.assertEqual(TripExpense.objects.count(), 0)


class TripExpenseReversalTests(TripExpenseBase):
    def test_reverse_returns_treasury_and_keeps_row_visible(self):
        before = self.treasury_balance()
        resp = self.create_expense()
        self.assertEqual(resp.status_code, 201, resp.content)
        expense_id = resp.data["id"]
        reverse = self.client.post(f"/api/logistics/trip-expenses/{expense_id}/reverse/", {}, format="json")
        self.assertEqual(reverse.status_code, 200, reverse.content)
        self.assertEqual(reverse.data["status"], TripExpense.Status.REVERSED)
        self.assertEqual(self.treasury_balance(), before)
        self.assertEqual(self.gl("6100"), Decimal("0.00"))
        self.assertEqual(TripExpense.objects.count(), 1)

    def test_double_reverse_refused(self):
        expense_id = self.create_expense().data["id"]
        self.client.post(f"/api/logistics/trip-expenses/{expense_id}/reverse/", {}, format="json")
        again = self.client.post(f"/api/logistics/trip-expenses/{expense_id}/reverse/", {}, format="json")
        self.assertEqual(again.status_code, 400, again.content)
        self.assertIn("معكوس", str(again.content, "utf-8"))

    def test_reversed_expense_excluded_from_profitability(self):
        expense_id = self.create_expense(amount="1000").data["id"]
        self.create_expense(amount="500", kind="TOLLS")
        report = trip_profitability_report(self.company)
        self.assertEqual(Decimal(report["by_trip"][0]["expenses_total"]), Decimal("1500"))
        self.client.post(f"/api/logistics/trip-expenses/{expense_id}/reverse/", {}, format="json")
        report = trip_profitability_report(self.company)
        self.assertEqual(Decimal(report["by_trip"][0]["expenses_total"]), Decimal("500"))
        self.assertEqual(Decimal(report["by_trip"][0]["profit"]), Decimal("9500"))


class TripProfitabilityTests(TripExpenseBase):
    def test_profit_per_trip_and_per_vehicle_with_cost_per_km(self):
        self.create_expense(amount="1500", kind="FUEL")
        self.create_expense(amount="500", kind="TOLLS")
        report = trip_profitability_report(self.company)
        trip_row = report["by_trip"][0]
        self.assertEqual(Decimal(trip_row["revenue"]), Decimal("10000"))
        self.assertEqual(Decimal(trip_row["expenses_total"]), Decimal("2000"))
        self.assertEqual(Decimal(trip_row["profit"]), Decimal("8000"))
        self.assertEqual(Decimal(trip_row["margin_percent"]), Decimal("80.00"))
        self.assertEqual(Decimal(trip_row["cost_per_km"]), Decimal("4.00"))
        self.assertEqual(Decimal(trip_row["revenue_per_km"]), Decimal("20.00"))
        self.assertEqual(Decimal(trip_row["expenses_by_kind"]["FUEL"]), Decimal("1500"))
        vehicle_row = report["by_vehicle"][0]
        self.assertEqual(vehicle_row["trips"], 1)
        self.assertEqual(Decimal(vehicle_row["distance_km"]), Decimal("500"))
        self.assertEqual(Decimal(vehicle_row["cost_per_km"]), Decimal("4.00"))
        self.assertEqual(Decimal(vehicle_row["fuel_cost_per_km"]), Decimal("3.00"))
        self.assertEqual(Decimal(vehicle_row["profit"]), Decimal("8000"))
        self.assertEqual(Decimal(report["totals"]["profit"]), Decimal("8000"))
        self.assertEqual(Decimal(report["totals"]["cost_per_km"]), Decimal("4.00"))

    def test_loss_shown_as_negative_profit(self):
        self.create_expense(amount="11000", kind="FUEL")
        report = trip_profitability_report(self.company)
        self.assertEqual(Decimal(report["by_trip"][0]["profit"]), Decimal("-1000"))
        self.assertEqual(Decimal(report["by_trip"][0]["margin_percent"]), Decimal("-10.00"))

    def test_vehicle_without_km_has_no_cost_per_km(self):
        self.trip.distance_km = Decimal("0")
        self.trip.save(update_fields=["distance_km"])
        self.create_expense(amount="700")
        report = trip_profitability_report(self.company)
        self.assertIsNone(report["by_vehicle"][0]["cost_per_km"])
        self.assertIsNone(report["by_vehicle"][0]["revenue_per_km"])

    def test_period_filter_excludes_trips_and_expenses_outside_range(self):
        old_trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=self.vehicle_obj,
            origin="طنطا",
            destination="المنصورة",
            # رحلة قديمة خارج الفترة: بفارق أيام من «النهاردة» لا بشهر ثابت
            # (في يناير يصبح «١ فبراير» بعد «١ يناير» فتصير الفترة معكوسة).
            trip_date=self.today - datetime.timedelta(days=60),
            revenue=Decimal("3000"),
            distance_km=Decimal("100"),
        )
        report = trip_profitability_report(
            self.company, date_from=self.today - datetime.timedelta(days=30), date_to=self.today
        )
        self.assertEqual([row["id"] for row in report["by_trip"]], [self.trip.pk])
        self.assertNotIn(old_trip.pk, [row["id"] for row in report["by_trip"]])

    def test_branch_scope_limits_report(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        vehicle2 = Vehicle.objects.create(
            company=self.company, branch=branch2, owner=self.owner, plate_number="ب ج د 456"
        )
        Trip.objects.create(
            company=self.company,
            branch=branch2,
            vehicle=vehicle2,
            origin="طنطا",
            destination="القاهرة",
            trip_date=self.today,
            revenue=Decimal("5000"),
            distance_km=Decimal("200"),
        )
        report = trip_profitability_report(self.company, branch=self.branch)
        self.assertEqual(len(report["by_trip"]), 1)
        self.assertEqual(report["by_trip"][0]["id"], self.trip.pk)
        whole = trip_profitability_report(self.company)
        self.assertEqual(len(whole["by_trip"]), 2)


class TripBranchIsolationTests(TripExpenseBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.treasury2 = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch2,
            name="صندوق الفرع الثاني",
            kind="CASH",
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        vehicle2 = Vehicle.objects.create(
            company=cls.company, branch=cls.branch2, owner=cls.owner, plate_number="ب ج د 456"
        )
        cls.trip2 = Trip.objects.create(
            company=cls.company,
            branch=cls.branch2,
            vehicle=vehicle2,
            origin="طنطا",
            destination="القاهرة",
            trip_date=cls.today,
            revenue=Decimal("4000"),
            distance_km=Decimal("150"),
        )
        cls.limited = User.objects.create_user(
            username="trip_branch_user",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.limited, cls.roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        super().setUp()
        self.limited_client = APIClient()
        self.limited_client.force_authenticate(user=self.limited)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.trip2.refresh_from_db()

    def test_branch_user_cannot_record_expense_on_other_branch_trip(self):
        resp = self.limited_client.post(
            "/api/logistics/trip-expenses/",
            {
                "trip": self.trip2.pk,
                "kind": "FUEL",
                "amount": "300",
                "expense_date": str(self.today),
                "payment_source": "TREASURY",
                "treasury_account": self.treasury2.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_branch_user_sees_only_own_branch_expenses(self):
        self.create_expense(amount="400")
        TripExpense.objects.create(
            company=self.company,
            branch=self.branch2,
            trip=self.trip2,
            vehicle=self.trip2.vehicle,
            kind="FUEL",
            amount=Decimal("900"),
            expense_date=self.today,
            account=self.fuel_account,
            payment_source=TripExpense.PaymentSource.ACCRUED,
            status=TripExpense.Status.POSTED,
        )
        resp = self.limited_client.get("/api/logistics/trip-expenses/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["amount"]), Decimal("400"))


class TripOdometerAndAlertsTests(TripExpenseBase):
    def test_odometer_and_last_maintenance_update_from_expense(self):
        self.vehicle_obj.odometer_km = Decimal("10000")
        self.vehicle_obj.maintenance_interval_km = Decimal("5000")
        self.vehicle_obj.last_maintenance_km = Decimal("8000")
        self.vehicle_obj.save()
        resp = self.create_expense(kind="MAINTENANCE", amount="2000", odometer_km="12500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.vehicle_obj.refresh_from_db()
        self.assertEqual(self.vehicle_obj.odometer_km, Decimal("12500.0"))
        self.assertEqual(self.vehicle_obj.last_maintenance_km, Decimal("12500.0"))

    def test_older_reading_does_not_roll_odometer_back(self):
        self.vehicle_obj.odometer_km = Decimal("20000")
        self.vehicle_obj.save()
        resp = self.create_expense(amount="300", odometer_km="19000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.vehicle_obj.refresh_from_db()
        self.assertEqual(self.vehicle_obj.odometer_km, Decimal("20000.0"))

    def test_license_and_insurance_and_maintenance_alerts(self):
        vehicle = self.vehicle_obj
        vehicle.license_expiry = self.today - __import__("datetime").timedelta(days=3)
        vehicle.insurance_expiry = self.today + __import__("datetime").timedelta(days=10)
        vehicle.insurance_policy_no = "POL-9"
        vehicle.odometer_km = Decimal("30000")
        vehicle.maintenance_interval_km = Decimal("10000")
        vehicle.last_maintenance_km = Decimal("19000")
        vehicle.save()
        rows = vehicle_alerts(self.company, today=self.today)
        kinds = {row["kind"]: row for row in rows}
        self.assertEqual(kinds["vehicle_license_expiry"]["severity"], "danger")
        self.assertEqual(kinds["vehicle_insurance_expiry"]["severity"], "warning")
        self.assertEqual(kinds["vehicle_maintenance_due"]["severity"], "danger")
        self.assertIn("30000", kinds["vehicle_maintenance_due"]["detail"])

    def test_alerts_appear_in_alert_center(self):
        self.vehicle_obj.license_expiry = self.today - __import__("datetime").timedelta(days=1)
        self.vehicle_obj.save()
        alerts = collect_alerts(self.company, today=self.today)["alerts"]
        self.assertIn("vehicle_license_expiry", [alert["kind"] for alert in alerts])

    def test_inactive_vehicle_has_no_alerts(self):
        self.vehicle_obj.status = Vehicle.Status.INACTIVE
        self.vehicle_obj.license_expiry = self.today - __import__("datetime").timedelta(days=1)
        self.vehicle_obj.save()
        self.assertEqual(vehicle_alerts(self.company, today=self.today), [])


class TripExpenseAttachmentTests(TripExpenseBase):
    def test_expense_document_allows_attachments(self):
        self.assertIn(("logistics", "tripexpense"), ALLOWED_MODELS)
        scope = scope_for("logistics", "tripexpense")
        self.assertIsNotNone(scope)
        self.assertEqual(scope.module, "logistics")
        self.assertEqual(scope.company_field, "company")
        self.assertEqual(scope.branch_field, "branch")

    def test_upload_receipt_image_on_expense(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        expense_id = self.create_expense().data["id"]
        upload = SimpleUploadedFile("receipt.png", b"\x89PNG\r\n\x1a\n", content_type="image/png")
        resp = self.client.post(
            "/api/attachments/files/",
            {"file": upload, "model": "logistics.tripexpense", "object_id": str(expense_id)},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        listed = self.client.get(
            f"/api/attachments/files/?company={self.company.pk}&model=logistics.tripexpense&object_id={expense_id}"
        )
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        self.assertEqual(len(rows), 1)


class TripRevenueTests(TripExpenseBase):
    def test_trip_revenue_and_distance_saved(self):
        resp = self.client.post(
            "/api/logistics/trips/",
            {
                "branch": self.branch.pk,
                "vehicle": self.vehicle_obj.pk,
                "origin": "القاهرة",
                "destination": "أسوان",
                "trip_date": str(self.today),
                "customer": self.customer.pk,
                "revenue": "7500",
                "distance_km": "900",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["revenue"]), Decimal("7500.00"))
        self.assertEqual(Decimal(resp.data["distance_km"]), Decimal("900.0"))
        self.assertEqual(resp.data["customer_name"], "عميل الرحلات")

    def test_negative_revenue_rejected(self):
        resp = self.client.post(
            "/api/logistics/trips/",
            {
                "branch": self.branch.pk,
                "vehicle": self.vehicle_obj.pk,
                "origin": "القاهرة",
                "destination": "أسوان",
                "revenue": "-100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_defaults_endpoint_returns_mapped_account(self):
        resp = self.client.get("/api/logistics/trip-expenses/defaults/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["account"]["code"], "6100")
        self.assertIn("FUEL", [item["value"] for item in resp.data["kinds"]])
