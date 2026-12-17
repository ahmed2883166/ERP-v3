"""بنود القسم ٣ من مراجعة ١٦ ديسمبر — النقل (٣/٢، ٣/٣)."""

import datetime
from decimal import Decimal

from core.models import Branch
from logistics.models import DriverCustody, InsuranceRelease, OwnerAdvance, OwnerSettlement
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
    """٣/٥: مطالبة وجهتها الشركة المشحون لها كانت تفتح ٢١٢٠ بلا مسار إقفال."""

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
        return self.client.post(f"/api/logistics/claims/{self.claim_id}/settle/", payload, format="json")

    def test_treasury_settlement_clears_2120_and_closes_claim(self):
        before = self.treasury.current_balance
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["claim_status"], "SETTLED")
        self.assertEqual(self.gl("2120"), Decimal("5000.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before - Decimal("5000"))
        # منع الإقفال مرتين
        again = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(again.status_code, 400, again.content)

    def test_discount_settlement_offsets_shipper_receivable(self):
        self.deliver(self.waybill_data["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [self.waybill_data["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        resp = self._settle({"method": "DISCOUNT", "amount": "5000", "sales_invoice": invoice_id})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["claim_status"], "SETTLED")
        self.assertEqual(self.gl("2120"), Decimal("5000.00"))

    def test_partial_amount_needs_explicit_write_off(self):
        resp = self._settle({"method": "TREASURY", "amount": "4000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._settle(
            {"method": "TREASURY", "amount": "4000", "treasury_account": self.treasury.pk, "write_off": True}
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["write_off"]), Decimal("1000.00"))
        self.assertEqual(resp.data["claim_status"], "SETTLED")
