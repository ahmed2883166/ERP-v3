"""عكس مستندات النقل: عهدة سائق، دفعة مقدمة، ومطالبة تأمين.

الغرض: مستند صُرف بمبلغ خطأ أو لسائق خطأ يُصحَّح بعكس نفسه — لا بخصم
جديد في تسوية يترك أثرين محاسبيين. العكس يردّ حركة الخزينة وقيدها،
ويُفرغ الرصيد، ويرفض العكس الثاني، ويرفض عكس مستند سبق خصمه في تسوية.
"""

from decimal import Decimal
from accounting.models import JournalLine
from accounting.services import get_account
from core.models import Branch
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Driver, DriverCustody, InsuranceRelease, OwnerAdvance, OwnerClaim, OwnerSettlement, Waybill
from .services import issue_driver_custody
from .tests import LogisticsBase


class LogisticsReversalBase(LogisticsBase):
    def custody(self, amount="1000", waybill_id=None):
        payload = {
            "driver": self.driver["id"],
            "owner": self.owner.pk,
            "amount": amount,
            "custody_date": str(self.today),
            "treasury_account": self.treasury.pk,
            "confirm_negative_treasury": True,
        }
        if waybill_id:
            payload["waybill"] = waybill_id
        resp = self.client.post("/api/logistics/driver-custodies/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def advance(self, amount="500"):
        resp = self.client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": amount,
                "advance_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def settle(self, waybill_id, **extra):
        payload = {
            "branch": self.branch.pk,
            "owner": self.owner.pk,
            "waybill_ids": [waybill_id],
            "settlement_date": str(self.today),
            "treasury_account": self.treasury.pk,
            "confirm_negative_treasury": True,
        }
        payload.update(extra)
        return self.client.post("/api/logistics/owner-settlements/", payload, format="json")

    def insurance_owner(self, amount="1000"):
        """صاحب عربية باتفاق احتجاز تأمين/ادخار ثابت على كل بوليصة."""
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_fixed": amount},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def insurance_claim(self, waybill_id, amount="250"):
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": waybill_id,
                "owner": self.owner.pk,
                "kind": "DAMAGE",
                "amount": amount,
                "reason": "تلفيات موثقة بمحضر",
                "deduction_source": "INSURANCE",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = resp.data
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def treasury_balance(self):
        self.treasury.refresh_from_db()
        return self.treasury.current_balance

    def assert_journals_balanced(self):
        for entry_id in JournalLine.objects.values_list("entry_id", flat=True).distinct():
            lines = JournalLine.objects.filter(entry_id=entry_id)
            self.assertEqual(
                sum((line.debit for line in lines), Decimal("0")),
                sum((line.credit for line in lines), Decimal("0")),
            )


class CustodyReversalTests(LogisticsReversalBase):
    def test_reverse_custody_returns_treasury_and_clears_driver_balance(self):
        before = self.treasury_balance()
        custody = self.custody("1000")
        self.assertEqual(self.treasury_balance(), before - Decimal("1000"))
        self.assertEqual(self.gl("1170"), Decimal("1000.00"))

        resp = self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self.treasury_balance(), before)
        self.assertEqual(self.gl("1170"), Decimal("0.00"))
        self.assertEqual(DriverCustody.objects.get(pk=custody["id"]).amount_recovered, Decimal("0.00"))
        self.assert_journals_balanced()

    def test_second_reverse_of_custody_is_refused(self):
        custody = self.custody("1000")
        resp = self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        balance = self.treasury_balance()
        resp = self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معكوسة بالفعل", str(resp.data))
        self.assertEqual(self.treasury_balance(), balance)
        self.assertEqual(self.gl("1170"), Decimal("0.00"))

    def test_reverse_is_refused_while_custody_is_partly_settled(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        custody = self.custody("1000", waybill_id=wb["id"])
        resp = self.settle(wb["id"], custodies=[{"id": custody["id"], "amount": "600"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        number = resp.data["number"]
        self.assertEqual(DriverCustody.objects.get(pk=custody["id"]).amount_recovered, Decimal("600.00"))
        self.assertEqual(self.gl("1170"), Decimal("400.00"))
        balance_after_settlement = self.treasury_balance()

        resp = self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مخصومة", str(resp.data))
        self.assertIn(number, str(resp.data))
        self.assertEqual(DriverCustody.objects.get(pk=custody["id"]).status, DriverCustody.Status.PARTIAL)
        self.assertEqual(self.treasury_balance(), balance_after_settlement)
        self.assertEqual(self.gl("1170"), Decimal("400.00"))

        # عكس التسوية أولًا يعيد العهدة مفتوحة، فيصير عكسها ممكنًا.
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(DriverCustody.objects.get(pk=custody["id"]).status, DriverCustody.Status.REVERSED)
        self.assertEqual(self.gl("1170"), Decimal("0.00"))
        self.assertEqual(self.treasury_balance(), Decimal("100000.00"))
        self.assert_journals_balanced()

    def test_reverse_is_refused_outside_the_users_branch(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        driver = Driver.objects.get(pk=self.driver["id"])
        owner = Supplier.objects.get(pk=self.owner.pk)
        # الصرف لفرع آخر يحتاج حساب خزينة من الفرع نفسه (حارس نطاق الخزينة).
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع الآخر",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=other,
            current_balance=Decimal("10000"),
        )
        foreign = issue_driver_custody(
            company=self.company,
            branch=other,
            waybill=None,
            driver=driver,
            owner=owner,
            amount="200",
            custody_date=self.today,
            treasury_account=other_cash,
            actor=self.admin,
        )
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/driver-custodies/{foreign.pk}/reverse/", {}, format="json")
        self.assertIn(resp.status_code, (403, 404), resp.content)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, DriverCustody.Status.OPEN)

        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post(f"/api/logistics/driver-custodies/{foreign.pk}/reverse/", {}, format="json")
        self.assertIn(resp.status_code, (403, 404), resp.content)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, DriverCustody.Status.OPEN)
        self.client.force_authenticate(user=self.admin)


class AdvanceReversalTests(LogisticsReversalBase):
    def test_reverse_advance_returns_treasury_and_clears_balance(self):
        before = self.treasury_balance()
        advance = self.advance("500")
        self.assertEqual(self.treasury_balance(), before - Decimal("500"))
        self.assertEqual(self.gl("1180"), Decimal("500.00"))

        resp = self.client.post(f"/api/logistics/owner-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self.treasury_balance(), before)
        self.assertEqual(self.gl("1180"), Decimal("0.00"))
        self.assert_journals_balanced()

    def test_second_reverse_of_advance_is_refused(self):
        advance = self.advance("500")
        resp = self.client.post(f"/api/logistics/owner-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/owner-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معكوسة بالفعل", str(resp.data))
        self.assertEqual(self.gl("1180"), Decimal("0.00"))
        self.assertEqual(OwnerAdvance.objects.get(pk=advance["id"]).status, OwnerAdvance.Status.REVERSED)

    def test_reverse_is_refused_while_advance_is_partly_settled(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        advance = self.advance("500")
        resp = self.settle(wb["id"], advances=[{"id": advance["id"], "amount": "200"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(OwnerAdvance.objects.get(pk=advance["id"]).amount_recovered, Decimal("200.00"))
        resp = self.client.post(f"/api/logistics/owner-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مخصومة", str(resp.data))
        self.assertEqual(OwnerAdvance.objects.get(pk=advance["id"]).status, OwnerAdvance.Status.PARTIAL)


class InsuranceClaimReversalTests(LogisticsReversalBase):
    def _settled_waybill_with_insurance(self):
        self.insurance_owner("1000")
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.settle(wb["id"])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2320"), Decimal("-1000.00"))
        return wb

    def test_reverse_insurance_claim_restores_2320(self):
        wb = self._settled_waybill_with_insurance()
        claim = self.insurance_claim(wb["id"], "250")
        self.assertEqual(claim["status"], "SETTLED")
        self.assertEqual(Decimal(claim["amount_applied"]), Decimal("250.00"))
        self.assertEqual(self.gl("2320"), Decimal("-750.00"))
        self.assertEqual(self.gl("2120"), Decimal("-250.00"))

        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(Decimal(resp.data["amount_applied"]), Decimal("0.00"))
        self.assertEqual(self.gl("2320"), Decimal("-1000.00"))
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assert_journals_balanced()

        resp = self.client.get("/api/logistics/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["owner_balances"][0]["insurance_balance"], "1000.00")
        self.assertEqual(resp.data["owner_balances"][0]["open_claims"], "0.00")

        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معكوسة بالفعل", str(resp.data))
        self.assertEqual(self.gl("2320"), Decimal("-1000.00"))

    def test_reverse_insurance_claim_is_refused_after_cash_release(self):
        wb = self._settled_waybill_with_insurance()
        claim = self.insurance_claim(wb["id"], "250")
        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "amount": "750",
                "release_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        release_id = resp.data["id"]
        balance = self.treasury_balance()

        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اعكس صرف التأمين أولًا", str(resp.data))
        self.assertEqual(self.treasury_balance(), balance)
        self.assertEqual(OwnerClaim.objects.get(pk=claim["id"]).status, OwnerClaim.Status.SETTLED)
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

        resp = self.client.post(f"/api/logistics/insurance-releases/{release_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(InsuranceRelease.objects.get(pk=release_id).status, InsuranceRelease.Status.REVERSED)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.gl("2320"), Decimal("-1000.00"))
        self.assert_journals_balanced()

    def test_draft_claim_cannot_be_reversed(self):
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "kind": "OTHER",
                "amount": "100",
                "reason": "مسودة لم تُعتمد",
                "deduction_source": "SETTLEMENT",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim_id = resp.data["id"]
        resp = self.client.post(f"/api/logistics/claims/{claim_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لم تُعتمد", str(resp.data))
        self.assertEqual(OwnerClaim.objects.get(pk=claim_id).status, OwnerClaim.Status.DRAFT)


class SettlementSourceClaimReversalTests(LogisticsReversalBase):
    def test_settlement_source_claim_reversal_after_settlement_reversed(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": wb["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "400",
                "reason": "عجز موثق بمحضر",
                "deduction_source": "SETTLEMENT",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = resp.data
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.settle(wb["id"], claims=[claim["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        self.assertEqual(OwnerClaim.objects.get(pk=claim["id"]).status, OwnerClaim.Status.SETTLED)

        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مخصومة", str(resp.data))

        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(OwnerClaim.objects.get(pk=claim["id"]).status, OwnerClaim.Status.REVERSED)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assert_journals_balanced()


class ReversedDocumentsInReportsTests(LogisticsReversalBase):
    def test_reversed_documents_leave_no_balance_in_reports(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        custody = self.custody("300", waybill_id=wb["id"])
        advance = self.advance("200")
        self.assertEqual(self.client.post(f"/api/logistics/driver-custodies/{custody['id']}/reverse/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/logistics/owner-advances/{advance['id']}/reverse/").status_code, 200)
        resp = self.client.get("/api/logistics/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        balances = resp.data["owner_balances"][0]
        self.assertEqual(balances["custody_remaining"], "0.00")
        self.assertEqual(balances["advances_remaining"], "0.00")
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).status, Waybill.Status.DELIVERED)
        self.assertEqual(OwnerSettlement.objects.count(), 0)
