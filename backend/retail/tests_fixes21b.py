"""fixes21b — نطاق الفرع على تحويلات المخزون: المستخدم المحدود بفرع
يرى فقط التحويلات التي فرعه مصدرها أو وجهتها، وفتح تحويل بين
فرعين آخرين بمعرّفه 404."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from permissions.services import assign_role, seed_default_roles
from retail.models import StockTransfer
from retail.tests import make_company


class StockTransferBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.branch3 = Branch.objects.create(company=self.company, name="فرع ثالث")
        roles = seed_default_roles(self.company)
        self.viewer = User.objects.create_user(
            username="branch-viewer",
            password="test-pass-123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, roles["viewer"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.viewer)
        today = datetime.date.today()
        self.outgoing = self._transfer(self.branch, self.branch2, "TRF-OUT", today)
        self.incoming = self._transfer(self.branch2, self.branch, "TRF-IN", today)
        self.foreign = self._transfer(self.branch2, self.branch3, "TRF-FOREIGN", today)

    def _transfer(self, from_branch, to_branch, number, today):
        return StockTransfer.objects.create(
            company=self.company,
            from_branch=from_branch,
            to_branch=to_branch,
            number=number,
            transfer_date=today,
        )

    def test_list_only_transfers_involving_own_branch(self):
        resp = self.client.get("/api/retail/transfers/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.outgoing.pk, self.incoming.pk})

    def test_retrieve_other_branches_transfer_is_404(self):
        resp = self.client.get(f"/api/retail/transfers/{self.foreign.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.get(f"/api/retail/transfers/{self.incoming.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_header_all_does_not_widen_branch_limited_user(self):
        resp = self.client.get("/api/retail/transfers/", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.outgoing.pk, self.incoming.pk})

    def test_admin_with_all_sees_every_transfer(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/retail/transfers/", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.outgoing.pk, self.incoming.pk, self.foreign.pk})
