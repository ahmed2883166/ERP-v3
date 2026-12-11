"""سطور الموازنة تُقرأ لسنة مالية واحدة.

الواجهة تطلب `?fiscal_year=` (Budgets.tsx) لتعرض شبكة سنة واحدة، لكن
`BudgetLineViewSet` لم يكن يفلتر به: كان يرجع سطور كل السنين، والواجهة
تجمع بالحساب والشهر، فتظهر في العمود نفسه مبالغ سنتين مدموجة — والحفظ
بعدها يكتب المبلغ المدموج في السنة المختارة، فينتقل رقم سنة إلى سنة.
القائمة الآن ترفض الطلب بلا سنة، وتقصره على السنة المطلوبة (والشركة
مقصورة أصلًا في CompanyScopedMixin).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_company_with_setup, create_fiscal_year

LINES_URL = "/api/budgets/lines/"


class BudgetLinesYearFilterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.expense = get_account(self.company, "6000")
        self.fy_2026 = create_fiscal_year(self.company, 2026)
        self.fy_2027 = create_fiscal_year(self.company, 2027)
        # نفس الحساب ونفس الشهر في سنتين: بلا فلتر كانا يظهران سطرين
        # متداخلين في خلية واحدة في الواجهة.
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy_2026,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy_2027,
            account=self.expense,
            month=1,
            amount=Decimal("900"),
        )

    def _list(self, **params):
        query = "&".join(f"{key}={value}" for key, value in params.items())
        return self.client.get(f"{LINES_URL}?{query}" if query else LINES_URL)

    def _rows(self, response):
        data = response.data
        return data["results"] if isinstance(data, dict) else data

    def test_list_returns_only_the_requested_year(self):
        resp = self._list(fiscal_year=self.fy_2027.pk)

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = self._rows(resp)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["fiscal_year"], self.fy_2027.pk)
        self.assertEqual(Decimal(rows[0]["amount"]), Decimal("900.00"))

    def test_list_requires_a_fiscal_year(self):
        resp = self._list()

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("السنة المالية", str(resp.data))

    def test_list_rejects_unparsable_fiscal_year(self):
        resp = self._list(fiscal_year="abc")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("السنة المالية", str(resp.data))

    def test_list_does_not_leak_another_companys_year(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other_company)
        other_year = create_fiscal_year(other_company, 2026)
        BudgetLine.objects.create(
            company=other_company,
            fiscal_year=other_year,
            account=get_account(other_company, "6000"),
            month=1,
            amount=Decimal("555"),
        )

        resp = self._list(fiscal_year=other_year.pk)

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._rows(resp), [])

    def test_detail_still_reads_a_single_line_without_the_param(self):
        line = BudgetLine.objects.get(company=self.company, fiscal_year=self.fy_2026)

        resp = self.client.get(f"{LINES_URL}{line.pk}/")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["fiscal_year"], self.fy_2026.pk)
