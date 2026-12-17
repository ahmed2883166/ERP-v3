"""مراجعة 16 ديسمبر — القسم 6، البند 15 (87): مراكز التكلفة لا تصلها
المستندات التشغيلية. المصروف المستحق صار يحمل مركز تكلفة اختياريًا
يُمرَّر لقيد المصروف، فيظهر في تقرير المصروفات التحليلية.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from accruals.models import Accrual
from cost_centers.models import CostCenter
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class AccrualCostCenterTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2026)
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.cost_center = CostCenter.objects.create(company=self.company, code="CC1", name="مبيعات")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, **extra):
        payload = {
            "expense_account": get_account(self.company, "6000").pk,
            "amount": "1000",
            "description": "إيجار",
            "due_date": "2026-02-01",
            "record_date": "2026-01-15",
        }
        payload.update(extra)
        return self.client.post("/api/accruals/accruals/", payload, format="json")

    def test_cost_center_reaches_the_journal_line(self):
        resp = self._create(cost_center=self.cost_center.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        accrual = Accrual.objects.get(pk=resp.data["id"])
        self.assertEqual(accrual.cost_center_id, self.cost_center.pk)
        lines = effective_journal_lines(self.company).filter(entry=accrual.record_journal)
        tagged = [line for line in lines if line.cost_center_id == self.cost_center.pk]
        self.assertEqual(len(tagged), 1)
        self.assertEqual(tagged[0].debit, Decimal("1000.00"))

    def test_accrual_without_cost_center_posts_normally(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        accrual = Accrual.objects.get(pk=resp.data["id"])
        self.assertIsNone(accrual.cost_center_id)
        self.assertIsNotNone(accrual.record_journal)

    def test_cost_center_of_another_company_is_refused(self):
        other = create_company_with_setup(name=unique_company_name())
        foreign = CostCenter.objects.create(company=other, code="X", name="غريب")
        resp = self._create(cost_center=foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Accrual.objects.filter(company=self.company).exists())
