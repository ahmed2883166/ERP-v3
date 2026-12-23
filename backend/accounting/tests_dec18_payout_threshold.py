"""حد اعتماد صرف النقل: الحقل والافتراضي وحدوده (M-074 — جزء الإعداد)."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountingSettings
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class PayoutApprovalThresholdTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin-threshold",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        assign_role(self.admin, roles["admin"], self.company, branch)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_default_threshold_is_fifty_thousand(self):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        self.assertEqual(settings_row.logistics_payout_approval_threshold, Decimal("50000"))

    def test_threshold_is_exposed_by_the_api(self):
        AccountingSettings.objects.get_or_create(company=self.company)
        resp = self.client.get(f"/api/accounting/account-settings/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(str(resp.data["logistics_payout_approval_threshold"])), Decimal("50000"))

    def test_zero_disables_the_gate(self):
        AccountingSettings.objects.get_or_create(company=self.company)
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"logistics_payout_approval_threshold": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        row = AccountingSettings.objects.get(company=self.company)
        self.assertEqual(row.logistics_payout_approval_threshold, Decimal("0"))

    def test_negative_threshold_is_refused(self):
        AccountingSettings.objects.get_or_create(company=self.company)
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"logistics_payout_approval_threshold": "-1"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        row = AccountingSettings.objects.get(company=self.company)
        self.assertEqual(row.logistics_payout_approval_threshold, Decimal("50000"))
