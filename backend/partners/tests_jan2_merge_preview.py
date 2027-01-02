"""ه١٤ — معاينة الدمج قبل تنفيذه: ماذا سينتقل، وما التعارضات، وبلا كتابة.

الشاشة تعرض المستندات والأرصدة وجهات الاتصال قبل التأكيد؛ المعاينة نفسها
يجب ألا تغيّر شيئًا: عدد الأطراف النشطة والمستندات كما هو بعد النداء.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Customer, PartnerContact
from permissions.services import assign_role, seed_default_roles


class MergePreviewTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="merge-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.primary = Customer.objects.create(
            company=self.company, name="شركة النور", phone="0100000001", opening_balance=Decimal("1000")
        )
        self.duplicate = Customer.objects.create(
            company=self.company, name="النور للتجارة", phone="0100000002", opening_balance=Decimal("500")
        )
        PartnerContact.objects.create(company=self.company, customer=self.duplicate, name="محاسب المورد")

    def _get(self, **params):
        client = APIClient()
        client.force_authenticate(user=self.user)
        return client.get(f"/api/partners/customers/{self.primary.pk}/merge-preview/", params)

    def test_preview_reports_what_moves_and_writes_nothing(self):
        before = Customer.objects.filter(company=self.company).count()
        resp = self._get(duplicate=self.duplicate.pk, company=self.company.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data["duplicate_id"], self.duplicate.pk)
        self.assertEqual(data["contacts"], 1)
        self.assertEqual(Decimal(data["balances"]["total"]), Decimal("1500"))
        self.assertTrue(data["needs_confirmation"])  # التليفونان مختلفان
        # لا كتابة: نفس العدد، والمكرر لسه مش معلَّم كمدموج.
        self.assertEqual(Customer.objects.filter(company=self.company).count(), before)
        self.duplicate.refresh_from_db()
        self.assertIsNone(self.duplicate.merged_into_id)

    def test_preview_refuses_merging_into_itself(self):
        resp = self._get(duplicate=self.primary.pk, company=self.company.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
