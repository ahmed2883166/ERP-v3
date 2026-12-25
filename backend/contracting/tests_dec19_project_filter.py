"""`?project=` في قوائم المقاولات: الفلتر يصل للخادم فعلًا.

شاشات الموديول (عقود، مقايسات، عقود باطن، مستخلصات، صرفيات مواد، إتلاف/فاقد،
تكاليف عمالة ومعدات، مصروفات مباشرة) كانت ترسل `?project=` والخادم يتجاهله،
فيختار المستخدم مشروعًا ويرى مستندات كل المشاريع. الاختبار يثبت أن الفلتر
يعمل على كل نقطة، وأن غيابه يعيد الكل، وأن معرّفًا غير رقمي يُرفض بوضوح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from .models import MaterialLoss, ProjectResourceCost
from .tests import make_approver, make_company
from .tests_company_scope import build_documents

TODAY = datetime.date.today()


class ContractingProjectFilterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.approver)
        self.a = build_documents(self.company, self.branch, "-A")
        self.b = build_documents(self.company, self.branch, "-B")
        for docs, suffix in ((self.a, "-A"), (self.b, "-B")):
            MaterialLoss.objects.create(
                company=self.company,
                branch=self.branch,
                project=docs["project"],
                product=docs["product"],
                number=f"ML{suffix}-1",
                quantity=Decimal("1"),
                reason=MaterialLoss.Reason.DAMAGE,
                loss_date=TODAY,
            )
            ProjectResourceCost.objects.create(
                company=self.company,
                branch=self.branch,
                project=docs["project"],
                treasury_account=docs["cash"],
                number=f"PRC{suffix}-1",
                kind=ProjectResourceCost.Kind.LABOR,
                description="عمالة",
                hours=Decimal("8"),
                rate=Decimal("75"),
                amount=Decimal("600"),
                cost_date=TODAY,
            )

    # عدد المستندات لكل مشروع في كل نقطة — يثبت أن الفلتر لا يخفي شيئًا من مشروعه.
    def _endpoints(self):
        return {
            "/api/contracting/contracts/": 1,
            "/api/contracting/boq-items/": 1,
            "/api/contracting/subcontractor-contracts/": 1,
            "/api/contracting/billings/": 4,
            "/api/contracting/material-issues/": 2,
            "/api/contracting/material-losses/": 1,
            "/api/contracting/project-resource-costs/": 1,
            "/api/contracting/direct-expenses/": 1,
        }

    def _rows(self, url):
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, f"{url} -> {resp.status_code}: {resp.content[:300]}")
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def test_project_param_filters_each_list(self):
        for url, per_project in self._endpoints().items():
            with self.subTest(url=url):
                unfiltered = self._rows(f"{url}?company={self.company.pk}")
                self.assertEqual(len(unfiltered), per_project * 2, f"{url} بلا فلتر")

                filtered = self._rows(f"{url}?company={self.company.pk}&project={self.a['project'].pk}")
                self.assertEqual(len(filtered), per_project, f"{url} مع فلتر المشروع")
                self.assertEqual({row["project"] for row in filtered}, {self.a["project"].pk})

                other = self._rows(f"{url}?company={self.company.pk}&project={self.b['project'].pk}")
                self.assertEqual({row["project"] for row in other}, {self.b["project"].pk})

    def test_non_numeric_project_is_rejected(self):
        for url in self._endpoints():
            with self.subTest(url=url):
                resp = self.client.get(f"{url}?company={self.company.pk}&project=abc")
                self.assertEqual(resp.status_code, 400, f"{url} -> {resp.status_code}")
                self.assertIn("project", resp.data)
