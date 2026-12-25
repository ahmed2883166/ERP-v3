"""مصروف الرحلة المستحق يُربط بمن دفعه (M-073 — جزء الربط)."""

from decimal import Decimal

from accounting.services import accounting_settings, get_account
from partners.models import Customer, Supplier

from .models import Driver, Trip, TripExpense, Vehicle
from .tests import LogisticsBase


class TripExpenseOwnerLinkTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        settings_row = accounting_settings(self.company)
        settings_row.trip_expense_account = get_account(self.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        self.trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=Vehicle.objects.get(pk=self.vehicle["id"]),
            driver=Driver.objects.get(pk=self.driver["id"]),
            customer=Customer.objects.create(company=self.company, name="عميل الرحلة"),
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=self.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("10000"),
            distance_km=Decimal("500"),
        )

    def _post(self, **overrides):
        payload = {
            "trip": self.trip.pk,
            "kind": "FUEL",
            "amount": "700",
            "expense_date": str(self.today),
            "payment_source": "ACCRUED",
        }
        payload.update(overrides)
        return self.client.post("/api/logistics/trip-expenses/", payload, format="json")

    def test_accrued_expense_defaults_to_the_vehicle_owner(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = TripExpense.objects.get(pk=resp.data["id"])
        self.assertEqual(expense.owner_id, self.trip.vehicle.owner_id)
        self.assertEqual(resp.data["owner_name"], self.trip.vehicle.owner.name)

    def test_explicit_owner_is_respected(self):
        other = Supplier.objects.create(company=self.company, name="صاحب آخر")
        resp = self._post(owner=other.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(TripExpense.objects.get(pk=resp.data["id"]).owner_id, other.pk)

    def test_owner_is_refused_on_a_treasury_expense(self):
        # «دفعه» على مصروف مدفوع من الخزينة ادعاء بأن أحدهم دفع وهو لم يدفع.
        other = Supplier.objects.create(company=self.company, name="صاحب لا يدفع")
        resp = self._post(payment_source="TREASURY", treasury_account=self.treasury.pk, owner=other.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المستحق فقط", str(resp.content, "utf-8"))
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_owner_from_another_company_is_refused(self):
        from core.models import Company

        stranger_company = Company.objects.create(name="شركة أخرى", currency=self.company.currency)
        stranger = Supplier.objects.create(company=stranger_company, name="صاحب شركة أخرى")
        resp = self._post(owner=stranger.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(TripExpense.objects.count(), 0)

    def test_treasury_expense_needs_no_owner(self):
        resp = self._post(payment_source="TREASURY", treasury_account=self.treasury.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(TripExpense.objects.get(pk=resp.data["id"]).owner_id)

    def test_accrued_expense_on_an_unowned_vehicle_is_saved_without_an_owner(self):
        # مركبة بلا صاحب بالتصميم: المسار يفضل شغال (مسجّل بلا صاحب)، لا يُقفل.
        Vehicle.objects.filter(pk=self.vehicle["id"]).update(owner=None)
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = TripExpense.objects.get()
        self.assertIsNone(expense.owner_id)
        self.assertIn("بلا صاحب عربية", resp.data["owner_warning"])

    def test_service_saves_accrued_expense_without_an_owner(self):
        from logistics.services import post_trip_expense

        Vehicle.objects.filter(pk=self.vehicle["id"]).update(owner=None)
        trip = Trip.objects.get(pk=self.trip.pk)
        expense = post_trip_expense(
            company=self.company,
            branch=self.branch,
            trip=trip,
            kind=TripExpense.Kind.FUEL,
            amount=Decimal("150"),
            payment_source=TripExpense.PaymentSource.ACCRUED,
            expense_date=self.today,
            actor=self.admin,
            owner=None,
        )
        self.assertIsNone(expense.owner_id)

    def test_protected_message_promises_no_archive_for_a_supplier(self):
        # رسالة الحذف العامة لا تدّعي وجود «أرشفة» (لا وجود لها: is_active فقط)،
        # ولا تحاول التعرف على المورد من السجلات المانعة.
        from django.db.models.deletion import ProtectedError

        from core.exceptions import _protected_message

        supplier = Supplier.objects.create(company=self.company, name="مورد مرتبط بمصروف")
        message = _protected_message(ProtectedError("محذوف", [supplier]))
        self.assertIn("لا يمكن الحذف", message)
        self.assertNotIn("أرشف", message)
