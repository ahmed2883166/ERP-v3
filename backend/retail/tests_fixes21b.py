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
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.branch3 = Branch.objects.create(company=cls.company, name="فرع ثالث")
        roles = seed_default_roles(cls.company)
        cls.viewer = User.objects.create_user(
            username="branch-viewer",
            password="test-pass-123",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.viewer, roles["viewer"], cls.company, cls.branch)
        today = datetime.date.today()
        cls.outgoing = cls._transfer(cls, cls.branch, cls.branch2, "TRF-OUT", today)
        cls.incoming = cls._transfer(cls, cls.branch2, cls.branch, "TRF-IN", today)
        cls.foreign = cls._transfer(cls, cls.branch2, cls.branch3, "TRF-FOREIGN", today)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.viewer)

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
