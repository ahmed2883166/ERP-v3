"""سقف الخصم في تسوية صاحب العربية لم يبقَ صامتًا (M-069).

قبل الإصلاح: المستحق المتاح كان يقتطع الخصومات بأولوية ثابتة (مطالبات ←
عهد ← دفعات) والباقي يبقى رصيدًا، والتسوية تُرحَّل بمبالغ أقل من المطلوب
بلا أي إشعار.
"""

from decimal import Decimal

from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import DriverCustody, OwnerClaim
from .services import create_owner_settlement
from .tests import LogisticsBase


class DeductionCapBase(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price()
        self.owner_obj = Supplier.objects.get(pk=self.owner.pk)
        TreasuryAccount.objects.filter(pk=self.treasury.pk).update(current_balance=Decimal("100000"))
        wb = self.waybill()
        for action in ("confirm", "start-transit"):
            self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
        resp = self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/",
            {"treasury_account": self.treasury.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.waybill_obj = __import__("logistics.models", fromlist=["Waybill"]).Waybill.objects.get(pk=wb["id"])
        # المستحق المتاح بعد التسليم ≈ 9,000؛ الخصومات المطلوبة أكبر منه.
        self.claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            amount=Decimal("9500"),
            reason="عجز كبير",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=self.today,
            status=OwnerClaim.Status.APPROVED,
        )
        self.custody = DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            driver=__import__("logistics.models", fromlist=["Driver"]).Driver.objects.get(pk=self.driver["id"]),
            owner=self.owner_obj,
            amount=Decimal("5000"),
            custody_date=self.today,
            treasury_account=self.treasury,
        )

    def _settle(self, **extra):
        return create_owner_settlement(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            waybill_ids=[self.waybill_obj.pk],
            treasury_account=self.treasury,
            claim_items=[{"id": self.claim.pk, "amount": "9500"}],
            custody_items=[{"id": self.custody.pk, "amount": "5000"}],
            actor=self.admin,
            **extra,
        )


class DeductionCapTests(DeductionCapBase):
    def test_partial_deduction_is_refused_by_default(self):
        from .services import PartialDeductionConfirmationRequired

        with self.assertRaises(PartialDeductionConfirmationRequired) as ctx:
            self._settle()
        message = str(ctx.exception)
        self.assertIn("لا يكفي", message)
        # اسم البند (سبب المطالبة/سائق العهدة) لا «kind #id».
        self.assertIn("عجز كبير", message)
        self.assertIn("عهدة سائق", message)
        self.assertNotIn("custodies #", message)
        self.assertNotIn("claims #", message)

    def test_duplicate_item_in_request_is_refused_upfront(self):
        # التكرار مرفوض من الأصل (لا يصل إلى حساب النقص)، فلا «نقص» وهمي.
        with self.assertRaisesMessage(ValueError, "مكرر"):
            create_owner_settlement(
                company=self.company,
                branch=self.branch,
                owner=self.owner_obj,
                waybill_ids=[self.waybill_obj.pk],
                treasury_account=self.treasury,
                claim_items=[{"id": self.claim.pk, "amount": "2000"}, {"id": self.claim.pk, "amount": "2000"}],
                actor=self.admin,
            )

    def test_explicit_confirmation_allows_partial_and_returns_shortfalls(self):
        settlement = self._settle(allow_partial_deductions=True)
        shortfalls = settlement.deduction_shortfalls
        self.assertTrue(shortfalls)
        custody_row = next(item for item in shortfalls if item["kind"] == "custodies")
        self.assertEqual(custody_row["id"], self.custody.pk)
        self.assertEqual(Decimal(custody_row["unapplied"]), Decimal("5000") - Decimal(custody_row["applied"]))

    def test_priority_order_is_written_to_the_audit_trail(self):
        from audit.models import AuditLog

        self._settle(allow_partial_deductions=True, deduction_priority=["custodies", "claims", "advances"])
        entry = AuditLog.objects.filter(resource_type="owner_settlement").order_by("-id").first()
        self.assertEqual(entry.details.get("deduction_priority"), ["custodies", "claims", "advances"])

    def test_priority_order_changes_which_item_is_fully_applied(self):
        settlement = self._settle(
            allow_partial_deductions=True,
            deduction_priority=["custodies", "claims", "advances"],
        )
        shortfalls = {item["kind"] for item in settlement.deduction_shortfalls}
        self.assertIn("claims", shortfalls)
        self.assertNotIn("custodies", shortfalls)

    def test_incomplete_priority_is_refused(self):
        with self.assertRaises(ValueError):
            self._settle(allow_partial_deductions=True, deduction_priority=["claims"])


class DeductionCapApiTests(DeductionCapBase):
    """نافذة التأكيد في الشاشة: 409 بكود وقائمة نقص، ثم 201 بترويسة التأكيد."""

    def _payload(self):
        return {
            "owner": self.owner_obj.pk,
            "waybill_ids": [self.waybill_obj.pk],
            "treasury_account": self.treasury.pk,
            "claims": [{"id": self.claim.pk, "amount": "9500"}],
            "custodies": [{"id": self.custody.pk, "amount": "5000"}],
        }

    def test_api_returns_structured_shortfall_then_accepts_confirmation(self):
        first = self.client.post("/api/logistics/owner-settlements/", self._payload(), format="json")
        self.assertEqual(first.status_code, 409, first.content)
        body = first.json()
        self.assertEqual(body["code"], "partial_deduction_confirmation_required")
        self.assertTrue(body["warnings"])
        self.assertIn("عهدة سائق", body["detail"])

        second = self.client.post(
            "/api/logistics/owner-settlements/",
            self._payload(),
            format="json",
            HTTP_X_CONFIRM_PARTIAL_DEDUCTIONS="true",
        )
        self.assertEqual(second.status_code, 201, second.content)
        self.assertTrue(second.json()["deduction_shortfalls"])
