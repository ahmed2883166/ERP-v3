"""BUG-M068: عكس تسوية صاحب العربية يوسم السطور والخصومات بدل حذفها.

قبل الإصلاح: `reverse_owner_settlement` كان بيعمل `line.delete()` و
`settlement.deductions.all().delete()`، فالتسوية المعكوسة تبقى مستندًا
فاضيًا بلا أي أثر لما كان فيها.
"""

import datetime
from decimal import Decimal

from unittest import mock

from django.db import IntegrityError, transaction

from logistics.models import (
    OwnerSettlement,
    OwnerSettlementLine,
    RoutePrice,
    SettlementDeduction,
)
from logistics.services import reverse_owner_settlement
from logistics.tests import LogisticsBase


class SettlementSoftReverseTests(LogisticsBase):
    def _post_settlement(self, waybill_id, date="2026-05-20"):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": date,
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _settled_waybill(self):
        # التسوية في 2026-05-20، وحارس T-02 يرفض تسوية قبل تاريخ التسليم
        # (خصم نقد قبل وقوع الخدمة). فالبوليصة تُحمَّل وتُسلَّم في أبريل،
        # والتستات تبقى تختبر عكس التسوية لا الحارس.
        price = self.route_price(price="10000")
        # سعر الخط ساري من 2026-01-01: البوليصة بقت في أبريل، وسعر
        # المساعد يبدأ من (اليوم − 30) فلا يسري على تاريخ أبريل.
        RoutePrice.objects.filter(pk=price["id"]).update(effective_from=datetime.date(2026, 1, 1))
        wb = self.waybill(pickup_date="2026-04-01")
        self._deliver_on(wb["id"], "2026-04-01")
        return wb["id"]

    def _deliver_on(self, waybill_id, delivery_date):
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/",
            {"delivery_date": delivery_date},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_reversal_keeps_lines_and_deductions_marked(self):
        """العكس يوسم السطور والخصومات ولا يحذفها، والمستند يبقى REVERSED."""
        waybill_id = self._settled_waybill()
        settlement_id = self._post_settlement(waybill_id)
        line = OwnerSettlementLine.objects.get(settlement_id=settlement_id)
        self.assertIsNone(line.reversed_at)

        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        settlement = OwnerSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, OwnerSettlement.Status.REVERSED)
        line.refresh_from_db()
        self.assertIsNotNone(line.reversed_at)
        self.assertEqual(OwnerSettlementLine.objects.filter(settlement_id=settlement_id).count(), 1)
        for deduction in SettlementDeduction.objects.filter(settlement_id=settlement_id):
            self.assertIsNotNone(deduction.reversed_at)

    def test_failure_after_the_journals_rolls_back_the_whole_reversal(self):
        """العكس معاملة واحدة: فشل خطوة بعد عكس القيود يتراجع عن كل شيء.

        الدالة كانت بلا @transaction.atomic وحدها بين كل عكوس الوساطة:
        ATOMIC_REQUESTS يحمي مسار الويب، لكن أي نداء خدمي (أمر إداري أو
        وكيل) كان يترك القيود معكوسة والمستند POSTED عند فشل لاحق.
        """
        waybill_id = self._settled_waybill()
        settlement_id = self._post_settlement(waybill_id)

        with mock.patch("logistics.services._log", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                reverse_owner_settlement(settlement_id, company=self.company, actor=self.admin)

        settlement = OwnerSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, OwnerSettlement.Status.POSTED)
        self.assertEqual(settlement.journal_entry.reversals.count(), 0)
        self.assertEqual(settlement.treasury_transaction.journal_entry.reversals.count(), 0)

    def test_waybill_can_be_settled_again_after_reversal_and_both_keep_their_lines(self):
        """البوليصة تتسوّى تاني بعد العكس، والتسويتين بيحتفظوا بسطورهم."""
        waybill_id = self._settled_waybill()
        first_id = self._post_settlement(waybill_id)
        resp = self.client.post(f"/api/logistics/owner-settlements/{first_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        second_id = self._post_settlement(waybill_id, date="2026-05-25")

        self.assertEqual(OwnerSettlementLine.objects.filter(waybill_id=waybill_id).count(), 2)
        live = OwnerSettlementLine.objects.filter(waybill_id=waybill_id, reversed_at__isnull=True)
        self.assertEqual(list(live.values_list("settlement_id", flat=True)), [second_id])

    def test_database_refuses_the_same_waybill_on_two_live_settlements(self):
        """القيد الشرطي في القاعدة يمنع سطرين حيين لنفس البوليصة — لا البايثون وحده."""
        waybill_id = self._settled_waybill()
        settlement_id = self._post_settlement(waybill_id)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OwnerSettlementLine.objects.create(
                settlement_id=settlement_id,
                waybill_id=waybill_id,
                entitlement=Decimal("1.00"),
            )
        # وبعد الوسم، نفس السطر يبقى مسموحًا: القيد على الحي فقط.
        OwnerSettlementLine.objects.filter(settlement_id=settlement_id).update(
            reversed_at=datetime.datetime(2026, 5, 21, tzinfo=datetime.timezone.utc)
        )
        line = OwnerSettlementLine.objects.create(
            settlement_id=settlement_id,
            waybill_id=waybill_id,
            entitlement=Decimal("1.00"),
        )
        self.assertIsNone(line.reversed_at)

    def test_reversed_settlement_cannot_be_reversed_twice(self):
        """عكس مستند معكوس مرفوض، والسطور تفضل موسومة بمرة واحدة."""
        waybill_id = self._settled_waybill()
        settlement_id = self._post_settlement(waybill_id)
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        first_stamp = OwnerSettlementLine.objects.get(settlement_id=settlement_id).reversed_at
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(
            OwnerSettlementLine.objects.get(settlement_id=settlement_id).reversed_at,
            first_stamp,
        )

    def test_claim_can_be_deducted_again_after_the_settlement_is_reversed(self):
        """بعد عكس التسوية، المطالبة تتخصم من جديد وتُعكس: يغطي فلتر حالة التسوية."""
        from logistics.models import OwnerClaim

        waybill_id = self._settled_waybill()
        owner = self.owner
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal("1000"),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            destination=OwnerClaim.Destination.USER,
            claim_date=datetime.date(2026, 5, 1),
            status=OwnerClaim.Status.APPROVED,
        )
        first_id = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": "2026-05-20",
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
                "claims": [{"id": claim.pk, "amount": "1000"}],
            },
            format="json",
        )
        self.assertEqual(first_id.status_code, 201, first_id.content)
        first_settlement = first_id.data["id"]
        self.assertEqual(SettlementDeduction.objects.filter(settlement_id=first_settlement).count(), 1)

        resp = self.client.post(f"/api/logistics/owner-settlements/{first_settlement}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        second = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": "2026-05-25",
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
                "claims": [{"id": claim.pk, "amount": "1000"}],
            },
            format="json",
        )
        self.assertEqual(second.status_code, 201, second.content)
        second_settlement = second.data["id"]

        self.assertEqual(SettlementDeduction.objects.filter(claim=claim).count(), 2)
        live = SettlementDeduction.objects.filter(claim=claim, reversed_at__isnull=True)
        self.assertEqual(list(live.values_list("settlement_id", flat=True)), [second_settlement])

        # بعد عكس التسوية الأولى، عكس المطالبة نفسها لازم يعدي: صف الخصم
        # موجود لكن تسويته REVERSED، وفلتر حالة التسوية هو ما يستبعده.
        resp = self.client.post(f"/api/logistics/owner-settlements/{second_settlement}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/logistics/claims/{claim.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        claim.refresh_from_db()
        self.assertEqual(claim.status, OwnerClaim.Status.REVERSED)

    def test_marked_deduction_on_a_posted_settlement_does_not_block_reversing_the_claim(self):
        """صف خصم موسوم داخل تسوية مرحّلة لا يمنع عكس المطالبة — فلتر الوسم نفسه."""
        from logistics.models import OwnerClaim

        waybill_id = self._settled_waybill()
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            amount=Decimal("1000"),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            destination=OwnerClaim.Destination.USER,
            claim_date=datetime.date(2026, 5, 1),
            status=OwnerClaim.Status.APPROVED,
        )
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [waybill_id],
                "settlement_date": "2026-05-20",
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
                "claims": [{"id": claim.pk, "amount": "1000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        # الوسم اليدوي: التسوية تفضل POSTED والصف موسوم — الحالة الوحيدة التي
        # يحكم فيها فلتر reversed_at وحده.
        SettlementDeduction.objects.filter(settlement_id=settlement_id).update(
            reversed_at=datetime.datetime(2026, 5, 21, tzinfo=datetime.timezone.utc)
        )
        # إرجاع الرصيد كما يفعل أي مسار عكس خصم واحد: المخصوم صفر والصف موسوم.
        OwnerClaim.objects.filter(pk=claim.pk).update(amount_applied=Decimal("0"))
        resp = self.client.post(f"/api/logistics/claims/{claim.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        claim.refresh_from_db()
        self.assertEqual(claim.status, OwnerClaim.Status.REVERSED)

    def test_serializer_shows_the_reversed_rows_marked(self):
        """تفاصيل التسوية تعرض السطر موسومًا reversed=True بعد العكس، وبFalse قبله."""
        waybill_id = self._settled_waybill()
        settlement_id = self._post_settlement(waybill_id)
        resp = self.client.get(f"/api/logistics/owner-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["reversed"] for row in resp.data["waybills"]], [False])

        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(f"/api/logistics/owner-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["reversed"] for row in resp.data["waybills"]], [True])
        self.assertTrue(all(row["reversed"] for row in resp.data["deductions"]))

    def test_owner_payable_returns_to_its_pre_settlement_balance(self):
        """بعد العكس 2000 يرجع لرصيده قبل التسوية، فالعكس مش بيمرّر فلوس مرتين."""
        waybill_id = self._settled_waybill()
        before = self.gl("2000")
        settlement_id = self._post_settlement(waybill_id)
        after_post = self.gl("2000")
        self.assertNotEqual(before, after_post)
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.gl("2000"), before)
