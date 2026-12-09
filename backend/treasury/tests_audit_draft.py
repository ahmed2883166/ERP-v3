"""تدقيق إنشاء مسودة تحويل الخزينة: حدث `create` بمن أنشأها ومتى.

الترحيل والعكس مسجّلان في TreasuryTransferViewSet، أما إنشاء المسودة نفسها
(التي يُبنى عليها طلب الاعتماد المالي) فكان يمر بلا أي أثر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransfer


class TreasuryTransferDraftAuditTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())

    def _create(self, *, draft):
        body = {
            "from_account": self.cash.pk,
            "to_account": self.bank.pk,
            "amount": "1500",
            "transfer_date": self.today,
            "description": "تحويل اختبار",
        }
        if draft:
            body["draft"] = True
        resp = self.client.post("/api/treasury/transfers/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _events(self, transfer_id):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type="treasury_transfer",
            object_id=transfer_id,
        ).order_by("created_at")

    def test_draft_creation_is_logged_with_snapshot_and_actor(self):
        transfer_id = self._create(draft=True)
        transfer = TreasuryTransfer.objects.get(pk=transfer_id)
        self.assertEqual(transfer.status, TreasuryTransfer.Status.DRAFT)

        events = self._events(transfer_id)
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.action, "create")
        self.assertEqual(event.user, self.user)
        self.assertIn("صندوق", event.label)
        self.assertIn("بنك", event.label)

        snapshot = event.details["snapshot"]
        self.assertEqual(snapshot["status"], "DRAFT")
        self.assertEqual(Decimal(snapshot["amount"]), Decimal("1500"))
        self.assertEqual(snapshot["from_account"], self.cash.pk)
        self.assertEqual(snapshot["to_account"], self.bank.pk)
        self.assertEqual(snapshot["transfer_date"], self.today)

    def test_direct_post_keeps_only_the_post_event(self):
        transfer_id = self._create(draft=False)
        self.assertEqual(TreasuryTransfer.objects.get(pk=transfer_id).status, TreasuryTransfer.Status.POSTED)
        events = self._events(transfer_id)
        self.assertEqual([event.action for event in events], ["post"])

    def test_draft_then_post_leaves_create_then_post(self):
        transfer_id = self._create(draft=True)
        resp = self.client.post(f"/api/treasury/transfers/{transfer_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(TreasuryTransfer.objects.get(pk=transfer_id).status, TreasuryTransfer.Status.POSTED)
        self.assertEqual([event.action for event in self._events(transfer_id)], ["create", "post"])
