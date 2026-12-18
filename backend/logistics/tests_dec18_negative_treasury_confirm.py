"""تأكيد الخزينة السالبة يمرّ باتساق في كل مسارات صرف النقل.

- ترويسة X-Confirm-Negative-Treasury وحدها (بلا حقل JSON) هي الطريقة التي
  تستخدمها الواجهة؛ تمرير False عند غياب الحقل كان يلغيها فيرجع العطل.
- النص "false" ليس تأكيدًا: bool("false") = True كان يفتح الصرف السالب.
- المسارات الستة: العهدة، الدفعة المقدمة، تسوية المطالبة، تسوية صاحب
  العربية، صرف التأمين، ومصروف الرحلة.
"""

from decimal import Decimal

from accounting.services import accounting_settings, get_account
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount

from .models import Driver, OwnerClaim, Trip, Vehicle
from .services import create_owner_settlement, post_trip_expense
from .tests import LogisticsBase


class NegativeTreasuryConfirmationTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        TreasuryAccount.objects.filter(pk=self.treasury.pk).update(current_balance=Decimal("0"))

    def _post(self, url, payload, header=None):
        extra = {"HTTP_X_CONFIRM_NEGATIVE_TREASURY": header} if header else {}
        return self.client.post(url, payload, format="json", **extra)

    def _custody_payload(self):
        return {
            "driver": self.driver["id"],
            "owner": self.owner.pk,
            "amount": "500",
            "custody_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }

    def _advance_payload(self):
        return {
            "owner": self.owner.pk,
            "amount": "300",
            "advance_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }

    def _claim(self):
        return OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=Supplier.objects.get(pk=self.owner.pk),
            amount=Decimal("200"),
            reason="خصم مشحون لها",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            destination=OwnerClaim.Destination.SHIPPER,
            claim_date=self.today,
            status=OwnerClaim.Status.APPROVED,
            amount_applied=Decimal("200"),
        )

    # ١) الترويسة وحدها
    def test_custody_header_only_confirmation_is_honoured(self):
        self.assertEqual(self._post("/api/logistics/driver-custodies/", self._custody_payload()).status_code, 409)
        resp = self._post("/api/logistics/driver-custodies/", self._custody_payload(), header="true")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_advance_header_only_confirmation_is_honoured(self):
        self.assertEqual(self._post("/api/logistics/owner-advances/", self._advance_payload()).status_code, 409)
        resp = self._post("/api/logistics/owner-advances/", self._advance_payload(), header="true")
        self.assertEqual(resp.status_code, 201, resp.content)

    # ٢) النص "false" ليس تأكيدًا
    def test_string_false_in_body_does_not_confirm(self):
        payload = self._custody_payload() | {"confirm_negative_treasury": "false"}
        self.assertEqual(self._post("/api/logistics/driver-custodies/", payload).status_code, 409)

    def test_string_false_in_body_does_not_confirm_claim_settlement(self):
        claim = self._claim()
        payload = {
            "method": "TREASURY",
            "amount": "200",
            "settlement_date": str(self.today),
            "treasury_account": self.treasury.pk,
            "confirm_negative_treasury": "false",
        }
        resp = self._post(f"/api/logistics/claims/{claim.pk}/settle/", payload)
        self.assertEqual(resp.status_code, 409, resp.content)

    def test_body_true_still_confirms(self):
        payload = self._claim() and {
            "method": "TREASURY",
            "amount": "200",
            "settlement_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }
        claim = self._claim()
        payload["confirm_negative_treasury"] = True
        resp = self._post(f"/api/logistics/claims/{claim.pk}/settle/", payload)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_header_confirms_claim_settlement(self):
        claim = self._claim()
        payload = {
            "method": "TREASURY",
            "amount": "200",
            "settlement_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }
        resp = self._post(f"/api/logistics/claims/{claim.pk}/settle/", payload, header="yes")
        self.assertEqual(resp.status_code, 201, resp.content)


class NegativeTreasuryServicePathsTests(LogisticsBase):
    """المسارات التي لا تُنادى من الواجهة مباشرة: التسوية ومصروف الرحلة."""

    def setUp(self):
        super().setUp()
        TreasuryAccount.objects.filter(pk=self.treasury.pk).update(current_balance=Decimal("0"))
        settings_row = accounting_settings(self.company)
        settings_row.trip_expense_account = get_account(self.company, "6100")
        settings_row.save(update_fields=["trip_expense_account", "updated_at"])
        self.trip = Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle=Vehicle.objects.get(pk=self.vehicle["id"]),
            driver=Driver.objects.get(pk=self.driver["id"]),
            customer=Customer.objects.create(company=self.company, name="عميل الرحلات"),
            origin="القاهرة",
            destination="الإسكندرية",
            trip_date=self.today,
            status=Trip.Status.COMPLETED,
            revenue=Decimal("10000"),
            distance_km=Decimal("500"),
        )

    def test_trip_expense_requires_then_accepts_confirmation(self):
        kwargs = dict(
            company=self.company,
            branch=self.branch,
            trip=self.trip,
            kind="FUEL",
            amount="700",
            expense_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        from treasury.services import NegativeTreasuryConfirmationRequired

        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_trip_expense(**kwargs)
        expense = post_trip_expense(**kwargs, confirm_negative_treasury=True)
        self.assertIsNotNone(expense.treasury_transaction_id)

    def test_owner_settlement_requires_then_accepts_confirmation(self):
        from treasury.services import NegativeTreasuryConfirmationRequired

        from .models import Waybill

        # رصيد صغير: التسليم يصرف مستحق صاحب العربية فينزل بالخزينة تحت الصفر.
        TreasuryAccount.objects.filter(pk=self.treasury.pk).update(current_balance=Decimal("100"))
        self.route_price()
        wb = self.waybill()
        for action in ("confirm", "start-transit", "deliver"):
            payload = {"treasury_account": self.treasury.pk} if action == "deliver" else {}
            resp = self.client.post(
                f"/api/logistics/waybills/{wb['id']}/{action}/",
                payload,
                format="json",
                HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
            )
            self.assertIn(resp.status_code, (200, 201), resp.content)
        delivered = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(delivered.status, Waybill.Status.DELIVERED)
        kwargs = dict(
            company=self.company,
            branch=self.branch,
            owner=delivered.owner,
            waybill_ids=[delivered.pk],
            treasury_account=self.treasury,
            actor=self.admin,
        )
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            create_owner_settlement(**kwargs)
        settlement = create_owner_settlement(**kwargs, confirm_negative_treasury=True)
        self.assertIsNotNone(settlement.treasury_transaction_id)
