"""فلتر «المشروع» في ربحية المشاريع بديل شاشة «تقارير تكلفة المشاريع».

الشاشة اتشالت (٢٧/١٢) بعد ما اتأكد إن محتواها موجود: نفس دالة
`project_cost_report` بتُنادى لكل مشروع في تقرير الربحية. الاختبار بيثبت
إن صف المشروع في التقرير = ناتج `project_cost_report` نفسه بنفس الأرقام،
وإن الفلتر بيرجّع مشروعًا واحدًا بس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from contracting.models import Project
from contracting.services import project_cost_report
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from reports.services import project_profitability_report

COMPARED_KEYS = ("revenue", "total_cost", "gross_profit", "estimate_at_completion", "outstanding")


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "contracting")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ProjectProfitabilityFilterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        client_partner = create_customer_with_opening(
            company=self.company, name="عميل المشروع", opening_balance=Decimal("0")
        )
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع النيل",
            client=getattr(client_partner, "customer", client_partner),
            start_date=datetime.date.today() - datetime.timedelta(days=30),
        )
        self.other = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع الدلتا",
            client=getattr(client_partner, "customer", client_partner),
            start_date=datetime.date.today() - datetime.timedelta(days=30),
        )

    def test_project_row_matches_project_cost_report(self):
        """صف المشروع في تقرير الربحية = تقرير تكلفة المشروع نفسه."""
        report = project_cost_report(self.project)
        payload = project_profitability_report(self.company, project=self.project.pk)
        self.assertEqual(payload["count"], 1)
        row = payload["rows"][0]
        self.assertEqual(row["project_id"], self.project.pk)
        for key in COMPARED_KEYS:
            if key not in report:
                continue
            self.assertEqual(
                Decimal(str(row[key])),
                Decimal(str(report[key])),
                f"{key} اختلف بين ربحية المشاريع وتقرير التكلفة",
            )

    def test_filter_returns_one_project_only(self):
        """الفلتر بيرجّع المشروع المطلوب وحده، وبلا فلتر بيرجّع الاثنين."""
        filtered = project_profitability_report(self.company, project=self.other.pk)
        self.assertEqual([row["project_id"] for row in filtered["rows"]], [self.other.pk])
        everything = project_profitability_report(self.company)
        self.assertEqual(everything["count"], 2)
