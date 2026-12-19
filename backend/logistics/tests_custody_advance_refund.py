"""BUG-M067: رد نقدي لعهدة سائق أو دفعة مقدمة — مستند واحد بنوع، ومساري تسوية منفصلين."""

import datetime
from decimal import Decimal

from .models import CustodyAdvanceRefund, DriverCustody, OwnerAdvance
from .tests import LogisticsBase


class CustodyAdvanceRefundTests(LogisticsBase):
    url = "/api/logistics/custody-advance-refunds/"

    def _custody(self, amount="5000"):
        resp = self.client.post(
            "/api/logistics/driver-custodies/",
            {
                "driver": self.driver["id"],
                "owner": self.owner.pk,
                "amount": amount,
                "custody_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _advance(self, amount="3000"):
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
        return resp.data["id"]

    def _refund(self, **payload):
        body = {
            "branch": self.branch.pk,
            "refund_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }
        body.update(payload)
        return self.client.post(self.url, body, format="json")

    def test_partial_custody_refund_credits_1170_and_raises_treasury(self):
        custody_id = self._custody("5000")
        balance_1170 = self.gl("1170")
        resp = self._refund(kind="CUSTODY", custody=custody_id, amount="2000")
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = DriverCustody.objects.get(pk=custody_id)
        self.assertEqual(Decimal(custody.amount_recovered), Decimal("2000.00"))
        self.assertEqual(custody.status, DriverCustody.Status.PARTIAL)
        self.assertEqual(self.gl("1170"), balance_1170 - Decimal("2000.00"))
        refund = CustodyAdvanceRefund.objects.get(pk=resp.data["id"])
        self.assertEqual(refund.kind, CustodyAdvanceRefund.Kind.CUSTODY)
        self.assertEqual(refund.status, CustodyAdvanceRefund.Status.POSTED)
        self.assertIsNotNone(refund.journal_entry_id)

    def test_full_advance_refund_closes_the_advance(self):
        advance_id = self._advance("3000")
        balance_1180 = self.gl("1180")
        resp = self._refund(kind="ADVANCE", advance=advance_id, amount="3000")
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = OwnerAdvance.objects.get(pk=advance_id)
        self.assertEqual(Decimal(advance.amount_recovered), Decimal("3000.00"))
        self.assertEqual(advance.status, OwnerAdvance.Status.RECOVERED)
        self.assertEqual(self.gl("1180"), balance_1180 - Decimal("3000.00"))

    def test_double_reversal_is_refused(self):
        """عكس الرد مرتين: التانية 400 والرصيد مايتحركش تاني."""
        custody_id = self._custody("5000")
        resp = self._refund(kind="CUSTODY", custody=custody_id, amount="2000")
        self.assertEqual(resp.status_code, 201, resp.content)
        refund_id = resp.data["id"]
        resp = self.client.post(f"{self.url}{refund_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        balance_after_first = self.gl("1170")
        resp = self.client.post(f"{self.url}{refund_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.gl("1170"), balance_after_first)
        self.assertEqual(DriverCustody.objects.get(pk=custody_id).amount_recovered, Decimal("0.00"))

    def test_database_refuses_a_row_that_mixes_custody_and_advance(self):
        """قيد CHECK في القاعدة نفسها: صف بنوع CUSTODY ومعه دفعة مقدمة ⇒ IntegrityError."""
        from django.db import IntegrityError, transaction

        custody_id = self._custody("1000")
        advance_id = self._advance("1000")
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustodyAdvanceRefund.objects.create(
                company=self.company,
                branch=self.branch,
                kind=CustodyAdvanceRefund.Kind.CUSTODY,
                custody_id=custody_id,
                advance_id=advance_id,
                amount=Decimal("100.00"),
                refund_date=self.today,
                treasury_account=self.treasury,
            )

    def test_future_refund_date_is_refused(self):
        custody_id = self._custody("1000")
        resp = self._refund(
            kind="CUSTODY",
            custody=custody_id,
            amount="500",
            refund_date=str(self.today + datetime.timedelta(days=3)),
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(CustodyAdvanceRefund.objects.count(), 0)

    def test_refund_above_the_remaining_is_refused(self):
        custody_id = self._custody("1000")
        resp = self._refund(kind="CUSTODY", custody=custody_id, amount="1500")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يتجاوز المتبقي", resp.json()[0])
        self.assertEqual(DriverCustody.objects.get(pk=custody_id).amount_recovered, Decimal("0.00"))

    def test_kind_must_match_the_document(self):
        advance_id = self._advance("1000")
        resp = self._refund(kind="CUSTODY", advance=advance_id, amount="500")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(CustodyAdvanceRefund.objects.count(), 0)

    def test_reversing_a_refund_restores_the_document_and_the_ledger(self):
        custody_id = self._custody("5000")
        balance_1170 = self.gl("1170")
        resp = self._refund(kind="CUSTODY", custody=custody_id, amount="2000")
        self.assertEqual(resp.status_code, 201, resp.content)
        refund_id = resp.data["id"]
        resp = self.client.post(f"{self.url}{refund_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        custody = DriverCustody.objects.get(pk=custody_id)
        self.assertEqual(Decimal(custody.amount_recovered), Decimal("0.00"))
        self.assertEqual(custody.status, DriverCustody.Status.OPEN)
        self.assertEqual(self.gl("1170"), balance_1170)
        self.assertEqual(CustodyAdvanceRefund.objects.get(pk=refund_id).status, CustodyAdvanceRefund.Status.REVERSED)
