"""تسوية صاحب العربية والإفراج عن التأمين: الحمولة تُفحص كمسلسل.

كان الـView يقرأ `request.data` مباشرة في الإنشاءين — نفس عيب صندوق
النثرية: لا تحقق على مستوى الحقل، وحقل مجهول يمرّ صامتًا. هنا يُثبَّت أن
الرفض صار برسالة حقل، وأن صاحب العربية والخزينة يُفحصان على مستوى الحقل.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class SettlementPayloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة نقل")
        activate_core_modules(cls.company)
        activate_activity(cls.company, "logistics")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        from core.models import User

        cls.user = User.objects.create_user(
            username="logi_admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.owner = Supplier.objects.create(company=cls.company, name="صاحب عربية")
        seed_default_chart(cls.company)
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            name="الخزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, url, body):
        return self.client.post(url, body, format="json")

    def test_settlement_requires_waybills(self):
        resp = self._post(
            "/api/logistics/owner-settlements/",
            {"owner": self.owner.pk, "waybill_ids": [], "treasury_account": self.treasury.pk},
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("waybill_ids", resp.data)

    def test_settlement_rejects_unknown_field(self):
        resp = self._post(
            "/api/logistics/owner-settlements/",
            {
                "owner": self.owner.pk,
                "waybill_ids": [1],
                "treasury_account": self.treasury.pk,
                "bogus_field": "x",
            },
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus_field", resp.data)

    def test_settlement_rejects_foreign_owner(self):
        other = create_company_with_setup(name="شركة تانية")
        foreign = Supplier.objects.create(company=other, name="صاحب شركة تانية")
        resp = self._post(
            "/api/logistics/owner-settlements/",
            {"owner": foreign.pk, "waybill_ids": [1], "treasury_account": self.treasury.pk},
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("owner", resp.data)

    def test_insurance_release_requires_positive_amount(self):
        resp = self._post(
            "/api/logistics/insurance-releases/",
            {"owner": self.owner.pk, "treasury_account": self.treasury.pk, "amount": "0"},
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_insurance_release_rejects_unknown_field(self):
        resp = self._post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "treasury_account": self.treasury.pk,
                "amount": Decimal("100"),
                "bogus_field": "x",
            },
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus_field", resp.data)
