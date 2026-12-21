"""بنود القسم ٣ من مراجعة ١٦ ديسمبر — النقل (٣/٢، ٣/٣)."""

import datetime
from decimal import Decimal

from core.models import Branch
from logistics.models import (
    DriverCustody,
    InsuranceRelease,
    OwnerAdvance,
    OwnerClaim,
    OwnerClaimSettlement,
    OwnerSettlement,
)
from logistics.services import create_owner_settlement, issue_driver_custody, issue_owner_advance, release_insurance
from logistics.tests import LogisticsBase
from logistics.tests_trip_expenses import TripExpenseBase


class TripWithPostedExpenseTests(TripExpenseBase):
    """٣/٣: رحلة عليها مصروف مرحّل 3,000 كانت تقبل revenue=1 وstatus=CANCELLED."""

    def _patch(self, payload):
        return self.client.patch(f"/api/logistics/trips/{self.trip.pk}/", payload, format="json")

    def test_revenue_status_and_vehicle_frozen_after_posted_expense(self):
        resp = self.create_expense()
        self.assertEqual(resp.status_code, 201, resp.content)

        resp = self._patch({"revenue": "1"})
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self._patch({"status": "CANCELLED"})
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self._patch({"trip_date": str(self.today - datetime.timedelta(days=5))})
        self.assertEqual(resp.status_code, 400, resp.content)

        self.trip.refresh_from_db()
        self.assertEqual(self.trip.revenue, Decimal("10000.00"))
        self.assertEqual(self.trip.status, "COMPLETED")
        self.assertEqual(self.trip.trip_date, self.today)

    def test_edit_allowed_before_any_expense_is_posted(self):
        resp = self._patch({"revenue": "12000"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.revenue, Decimal("12000.00"))


class WaybillInvoiceDraftFrozenTests(LogisticsBase):
    """٣/٢: فاتورة بوالص مسودة كانت تقبل discount_total/branch/exchange_rate/wht_rate."""

    def setUp(self):
        super().setUp()
        self.route_price(price="10000")
        waybill = self.waybill(owner_price="9000")
        self.deliver(waybill["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [waybill["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice = resp.data
        self.url = f"/api/retail/invoices/{self.invoice['id']}/"

    def test_document_discount_frozen(self):
        resp = self.client.patch(self.url, {"discount_total": "9000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.get(self.url)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("10000.00"))

    def test_branch_frozen(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ب")
        resp = self.client.patch(self.url, {"branch": other_branch.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_exchange_rate_frozen(self):
        resp = self.client.patch(self.url, {"exchange_rate": "2"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_withholding_rate_still_settable_before_posting(self):
        # خصم المنبع يُضبط على الفاتورة نفسها (البوليصة لا تحمله) ولا يغيّر
        # الإيراد — فتجديده على المسودة سلوك مقصود تحميه اختبارات WHT.
        resp = self.client.patch(self.url, {"wht_rate": "1"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)


class FutureDatedLogisticsDocumentsTests(TripExpenseBase):
    """٣/٧: عهدة/دفعة مقدمة/تسوية/صرف تأمين بتاريخ مستقبلي كانت تُرحَّل بقيد مؤرخ مستقبلًا."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.future = cls.today + datetime.timedelta(days=30)

    def test_owner_advance_future_date_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            issue_owner_advance(
                company=self.company,
                branch=self.branch,
                owner=self.owner,
                amount="1000",
                advance_date=self.future,
                treasury_account=self.treasury,
            )
        self.assertEqual(OwnerAdvance.objects.count(), 0)

    def test_settlement_future_date_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            create_owner_settlement(
                company=self.company,
                branch=self.branch,
                owner=self.owner,
                waybill_ids=[999],
                settlement_date=self.future,
            )
        self.assertEqual(OwnerSettlement.objects.count(), 0)

    def test_insurance_release_future_date_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            release_insurance(
                company=self.company,
                branch=self.branch,
                owner=self.owner,
                amount="100",
                release_date=self.future,
                treasury_account=self.treasury,
            )
        self.assertEqual(InsuranceRelease.objects.count(), 0)

    def test_driver_custody_future_date_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            issue_driver_custody(
                company=self.company,
                branch=self.branch,
                waybill=None,
                driver=self.driver_obj,
                owner=self.owner,
                amount="100",
                custody_date=self.future,
                treasury_account=self.treasury,
            )
        self.assertEqual(DriverCustody.objects.count(), 0)


class OwnerClaimSettlementTests(LogisticsBase):
    """٣/٥: مطالبة وجهتها الشركة المشحون لها — ٢١٢٠ يُقفل بعد خصمها من صاحب العربية.

    الالتزام على ٢١٢٠ لا يُرحَّل إلا بخصم المطالبة من مستحقات صاحب العربية
    (أو من تأمينه عند الاعتماد)، فسدادها للشركة المشحون لها قبل الخصم كان
    يخصم ٢١٢٠ بلا رصيد دائن (أصل وهمي 5,000) ويُقفل المطالبة بلا خصم
    فيُدفع لصاحب العربية كاملًا، والمسار الصحيح بعد الخصم كان مرفوضًا 400.
    """

    def setUp(self):
        super().setUp()
        self.route_price(price="10000")
        self.waybill_data = self.waybill(owner_price="9000")
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "waybill": self.waybill_data["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "5000",
                "reason": "عجز حمولة",
                "destination": "SHIPPER",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{self.claim_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)

    def _settle(self, payload):
        return self.accountant_client.post(f"/api/logistics/claims/{self.claim_id}/settle/", payload, format="json")

    def _deliver_and_invoice(self):
        self.deliver(self.waybill_data["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [self.waybill_data["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        return invoice_id

    def _deduct_from_owner(self, amount="5000"):
        """خصم المطالبة من مستحقات صاحب العربية — الطريق الصحيح قبل السداد."""
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [self.waybill_data["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [{"id": self.claim_id, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_settling_before_the_owner_deduction_is_refused_and_creates_no_asset(self):
        """السداد قبل الخصم مرفوض برسالة واضحة — لا أصل وهمي ولا مطالبة مقفلة."""
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لم تُخصم بعد", str(resp.content, "utf-8"))
        self.assertFalse(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())
        # لا قيد ولا خصم: ٢١٢٠ صفر، والمالية لم تُمسّ.
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))
        # المطالبة باقية معتمدة وغير مخصومة، فتُخصم بعدها في تسوية صاحب العربية.
        claim = OwnerClaim.objects.get(pk=self.claim_id)
        self.assertEqual(claim.status, OwnerClaim.Status.APPROVED)
        self.assertEqual(claim.amount_applied, Decimal("0"))
        self.deliver(self.waybill_data["id"])
        settlement = self._deduct_from_owner()
        self.assertEqual(settlement["net_paid"], "3910.00")  # 4000 − خصم منبع ١٪ على 9000 = 90
        self.assertEqual(self.gl("2120"), Decimal("-5000.00"))

    def test_treasury_settlement_after_deduction_clears_2120(self):
        """بعد الخصم: صافي صاحب العربية 4,000، ثم سداد 5,000 للشركة يقفل ٢١٢٠."""
        self.deliver(self.waybill_data["id"])
        settlement = self._deduct_from_owner()
        self.assertEqual(settlement["claims_total"], "5000.00")
        self.assertEqual(settlement["net_paid"], "3910.00")  # 4000 − خصم منبع ١٪ على 9000 = 90
        self.assertEqual(self.gl("2120"), Decimal("-5000.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("96090.00"))  # الفرق = خصم المنبع ٩٠

        before = self.treasury.current_balance
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["claim_status"], "SETTLED")
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before - Decimal("5000"))
        # منع الإقفال مرتين
        again = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(again.status_code, 400, again.content)

    def test_discount_settlement_after_deduction_offsets_shipper_invoice(self):
        invoice_id = self._deliver_and_invoice()
        self.assertEqual(self.gl("1100"), Decimal("10000.00"))
        self._deduct_from_owner()
        resp = self._settle({"method": "DISCOUNT", "amount": "5000", "sales_invoice": invoice_id})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assertEqual(self.gl("1100"), Decimal("5000.00"))

    def test_partial_amount_after_deduction_leaves_the_rest_on_2120(self):
        """سداد 4,000 من 5,000: الباقي يبقى دائنًا على ٢١٢٠، والشطب اختيار صريح."""
        self.deliver(self.waybill_data["id"])
        self._deduct_from_owner()
        resp = self._settle({"method": "TREASURY", "amount": "4000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["write_off"]), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("-1000.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        resp = self._settle(
            {
                "method": "TREASURY",
                "amount": "1000",
                "treasury_account": self.treasury.pk,
                "write_off": True,
                "notes": "تنازل موثق",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))

    def test_settlement_is_capped_by_what_was_actually_deducted(self):
        """خصم جزئي 3,000 لا يسمح بسداد 5,000: ٢١٢٠ لا يُدفع منه أكثر مما دخل."""
        self.deliver(self.waybill_data["id"])
        settlement = self._deduct_from_owner(amount="3000")
        self.assertEqual(settlement["claims_total"], "3000.00")
        self.assertEqual(self.gl("2120"), Decimal("-3000.00"))
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يتجاوز المخصوم", str(resp.content, "utf-8"))
        resp = self._settle({"method": "TREASURY", "amount": "3000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        # الباقي 2,000 ما زال مستحقًا على صاحب العربية ولم يُقفل بسداد الشركة.
        claim = OwnerClaim.objects.get(pk=self.claim_id)
        self.assertEqual(claim.status, OwnerClaim.Status.PARTIAL)
        self.assertEqual(claim.remaining, Decimal("2000.00"))

    def test_second_deduction_can_pay_the_remaining_shipper_liability(self):
        self.deliver(self.waybill_data["id"])
        self._deduct_from_owner(amount="3000")
        account = self.treasury.pk
        first = self._settle({"method": "TREASURY", "amount": "3000", "treasury_account": account})
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))

        second_waybill = self.waybill(owner_price="9000")
        self.deliver(second_waybill["id"])
        first_waybill = self.waybill_data
        self.waybill_data = second_waybill
        self._deduct_from_owner(amount="2000")
        self.waybill_data = first_waybill
        self.assertEqual(self.gl("2120"), Decimal("-2000.00"))

        second = self._settle({"method": "TREASURY", "amount": "2000", "treasury_account": account})
        self.assertEqual((second.status_code, self.gl("2120")), (201, Decimal("0.00")), second.content)
        detail = self.client.get(f"/api/logistics/claims/{self.claim_id}/").data
        self.assertEqual(detail["shipper_remaining"], "0.00")
        self.assertEqual({row["amount"] for row in detail["shipper_settlements"]}, {"3000.00", "2000.00"})
        extra = self._settle({"method": "TREASURY", "amount": "1", "treasury_account": account})
        self.assertEqual(extra.status_code, 400, extra.content)
        reversed_one = self.client.post(
            f"/api/logistics/claims/{self.claim_id}/reverse-settlement/",
            {"settlement": first.data["id"]},
            format="json",
        )
        self.assertEqual(reversed_one.status_code, 200, reversed_one.content)
        self.assertEqual(self.gl("2120"), Decimal("-3000.00"))

    def test_insurance_claim_is_settled_after_its_approval_deduction(self):
        """مطالبة التأمين تُخصم عند الاعتماد، فسدادها بعدها مسموح بلا تسوية صاحب عربية."""
        self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_fixed": "1000"},
            format="json",
        )
        wb = self.waybill(owner_price="9000")
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": wb["id"],
                "owner": self.owner.pk,
                "kind": "DAMAGE",
                "amount": "1000",
                "reason": "تلفيات موثقة",
                "deduction_source": "INSURANCE",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SETTLED")
        self.assertEqual(self.gl("2320"), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("-1000.00"))
        resp = self.accountant_client.post(
            f"/api/logistics/claims/{claim_id}/settle/",
            {"method": "TREASURY", "amount": "1000", "treasury_account": self.treasury.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))


class OwnerClaimSettlementReversalTests(LogisticsBase):
    """عكس سداد المطالبة للشركة المشحون لها — المسار الوحيد لتصحيح سداد خاطئ.

    بلا عكس كان خطأ المبلغ أو الطريقة بلا إصلاح، ولا يمكن إعادة السداد
    (قيد فريد على المطالبة). العكس يردّ ٢١٢٠ لحالته الدائنة ويفتح السداد
    من جديد، ولا يُقبل ما دام خصم صاحب العربية قائمًا.
    """

    def setUp(self):
        super().setUp()
        self.route_price(price="10000")
        self.waybill_data = self.waybill(owner_price="9000")
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "waybill": self.waybill_data["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "5000",
                "reason": "عجز حمولة",
                "destination": "SHIPPER",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{self.claim_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)

    def _deduct(self, already_delivered=False):
        if not already_delivered:
            self.deliver(self.waybill_data["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [self.waybill_data["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [{"id": self.claim_id, "amount": "5000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.owner_settlement_id = resp.data["id"]
        return resp.data

    def _settle(self, payload):
        return self.accountant_client.post(f"/api/logistics/claims/{self.claim_id}/settle/", payload, format="json")

    def _reverse_settlement(self):
        return self.client.post(f"/api/logistics/claims/{self.claim_id}/reverse-settlement/", {}, format="json")

    def test_reversal_restores_2120_and_allows_a_correct_settlement_again(self):
        self._deduct()
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("91090.00"))  # الفرق = خصم المنبع
        claim = OwnerClaim.objects.get(pk=self.claim_id)
        # الشاشة ترى السداد القائم على المطالبة.
        resp = self.client.get(f"/api/logistics/claims/{self.claim_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["shipper_settlement"]["amount"], "5000.00")
        self.assertEqual(resp.data["shipper_settlement"]["method"], "TREASURY")

        resp = self._reverse_settlement()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        # ٢١٢٠ رجع دائنًا 5,000 والنقد رجع، والخصم من صاحب العربية قائم.
        self.assertEqual(self.gl("2120"), Decimal("-5000.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("96090.00"))  # الفرق = خصم المنبع ٩٠
        claim.refresh_from_db()
        self.assertEqual(claim.status, OwnerClaim.Status.SETTLED)
        self.assertEqual(claim.amount_applied, Decimal("5000"))
        self.assertFalse(
            OwnerClaimSettlement.objects.filter(claim=claim, status=OwnerClaimSettlement.Status.POSTED).exists()
        )
        resp = self.client.get(f"/api/logistics/claims/{self.claim_id}/")
        self.assertIsNone(resp.data["shipper_settlement"])

        # السداد الصحيح من جديد مسموح (بلا قيد فريد عالق).
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assertEqual(OwnerClaimSettlement.objects.filter(claim=claim).count(), 2)

    def test_reversing_twice_is_refused(self):
        self._deduct()
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._reverse_settlement().status_code, 200)
        again = self._reverse_settlement()
        self.assertEqual(again.status_code, 400, again.content)
        self.assertIn("ليس لها تسوية قائمة", str(again.content, "utf-8"))

    def test_reversal_restores_the_write_off_entry_too(self):
        self.deliver(self.waybill_data["id"])
        self._deduct(already_delivered=True)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [self.waybill_data["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        resp = self._settle(
            {
                "method": "DISCOUNT",
                "amount": "4000",
                "sales_invoice": invoice_id,
                "write_off": True,
                "notes": "تنازل موثق عن ١٠٠٠",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        self.assertEqual(self.gl("4200"), Decimal("-1000.00"))
        self.assertEqual(self.gl("1100"), Decimal("6000.00"))

        resp = self._reverse_settlement()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("-5000.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        self.assertEqual(self.gl("1100"), Decimal("10000.00"))

    def test_owner_deduction_cannot_be_reversed_while_the_shipper_is_paid(self):
        self._deduct()
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/logistics/owner-settlements/{self.owner_settlement_id}/reverse/", {}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اعكس تسوية المطالبة أولًا", str(resp.content, "utf-8"))
        # بعد عكس السداد يصبح عكس خصم صاحب العربية ممكنًا ويعود ٢١٢٠ صفرًا.
        self.assertEqual(self._reverse_settlement().status_code, 200)
        resp = self.client.post(
            f"/api/logistics/owner-settlements/{self.owner_settlement_id}/reverse/", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))
        claim = OwnerClaim.objects.get(pk=self.claim_id)
        self.assertEqual(claim.status, OwnerClaim.Status.APPROVED)
        self.assertEqual(claim.amount_applied, Decimal("0"))

    def test_claim_reversal_is_refused_while_it_is_settled_to_the_shipper(self):
        self._deduct()
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/logistics/claims/{self.claim_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اعكس تسوية المطالبة أولًا", str(resp.content, "utf-8"))
