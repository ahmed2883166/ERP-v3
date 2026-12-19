"""M-024/ب — عمالة ومعدات مهيكلة على المشروع (ساعات × سعر).

قبل المستند ده كانت تكلفة المشروع تعرف المواد والمصروف المباشر ومقاولي
الباطن فقط؛ العمالة والمعدات كانت تخرج من الخزينة كمصروف عام بلا مشروع.
"""

import datetime
from decimal import Decimal
from decimal import Decimal as D

from django.test import TestCase, override_settings

from accounting.services import get_account, post_journal
from treasury.models import TreasuryAccount

from .models import Project, ProjectResourceCost
from .services import post_project_resource_cost, project_cost_report, reverse_project_resource_cost
from .tests import make_approver, make_company

TODAY = datetime.date(2026, 12, 19)


@override_settings(TEST_TODAY=TODAY)
class ProjectResourceCostTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج سكني", status="ACTIVE", budget=D("100000")
        )
        # تمويل الصندوق بقيد فعلي: رصيد الحقل وحده لا يمنع تحذير الخزينة السالبة.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 1),
            description="رأس مال",
            lines=[
                {"account": "1000", "debit": D("50000"), "credit": D("0")},
                {"account": "3000", "debit": D("0"), "credit": D("50000")},
            ],
            branch=self.branch,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("50000"),
        )

    def _cost(self, kind=ProjectResourceCost.Kind.LABOR, hours="8", rate="50", date=None):
        return ProjectResourceCost.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            kind=kind,
            description="نجار مسلح — ٢ عمال" if kind == ProjectResourceCost.Kind.LABOR else "ونش ٢٥ طن",
            hours=D(hours),
            rate=D(rate),
            cost_date=date or TODAY,
            treasury_account=self.cash,
            created_by=self.user,
        )

    def test_labor_cost_is_posted_to_the_project_and_the_cash_box(self):
        cost = post_project_resource_cost(self._cost().pk, company=self.company, actor=self.approver)
        self.assertEqual(cost.status, ProjectResourceCost.Status.POSTED)
        self.assertEqual(cost.amount, D("400.00"))  # 8 × 50
        self.assertTrue(cost.number.startswith("PRC"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("49600.00"))
        report = project_cost_report(self.project)
        self.assertEqual(report["labor_cost"], D("400.00"))
        self.assertEqual(report["equipment_cost"], D("0"))
        self.assertEqual(report["total_cost"], D("400.00"))

    def test_equipment_cost_is_separated_from_labor_in_the_report(self):
        post_project_resource_cost(
            self._cost(kind=ProjectResourceCost.Kind.EQUIPMENT, hours="4", rate="250").pk,
            company=self.company,
            actor=self.approver,
        )
        post_project_resource_cost(self._cost().pk, company=self.company, actor=self.approver)
        report = project_cost_report(self.project)
        self.assertEqual(report["equipment_cost"], D("1000.00"))
        self.assertEqual(report["labor_cost"], D("400.00"))
        self.assertEqual(report["total_cost"], D("1400.00"))

    def test_reversing_returns_the_money_and_clears_the_project_cost(self):
        cost = post_project_resource_cost(self._cost().pk, company=self.company, actor=self.approver)
        reversed_cost = reverse_project_resource_cost(cost.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_cost.status, ProjectResourceCost.Status.REVERSED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("50000.00"))
        self.assertEqual(project_cost_report(self.project)["total_cost"], D("0"))

    def test_zero_hours_is_refused(self):
        cost = self._cost(hours="0")
        with self.assertRaisesMessage(ValueError, "الساعات"):
            post_project_resource_cost(cost.pk, company=self.company, actor=self.approver)

    def test_future_date_is_refused(self):
        cost = self._cost(date=TODAY + datetime.timedelta(days=2))
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            post_project_resource_cost(cost.pk, company=self.company, actor=self.approver)

    def test_budget_block_applies_to_labor_and_equipment(self):
        self.company.block_over_budget_expense = True
        self.company.save(update_fields=["block_over_budget_expense"])
        self.project.budget = D("100")
        self.project.save(update_fields=["budget"])
        from core.models import User

        plain = User.objects.create_user(username="plain-prc", password="x", company=self.company, branch=self.branch)
        cost = self._cost(hours="8", rate="50")  # 400 > 100
        with self.assertRaisesMessage(ValueError, "تمنع الصرف فوق الميزانية"):
            post_project_resource_cost(cost.pk, company=self.company, actor=plain)

    def test_api_create_and_post(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/contracting/project-resource-costs/",
            {
                "project": self.project.pk,
                "branch": self.branch.pk,
                "kind": "EQUIPMENT",
                "description": "لودر ٣ ساعات",
                "hours": "3",
                "rate": "200",
                "cost_date": str(TODAY),
                "treasury_account": self.cash.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = client.post(f"/api/contracting/project-resource-costs/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.data["status"], ProjectResourceCost.Status.POSTED)
        self.assertEqual(Decimal(str(posted.data["amount"])), Decimal("600.00"))
