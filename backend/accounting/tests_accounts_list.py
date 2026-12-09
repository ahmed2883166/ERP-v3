"""قائمة الحسابات: GET /api/accounting/accounts/ لمستخدم عادي.

عيب 2026-12-09: ChartOfAccountSerializer._company كانت تقرأ
self.instance.company، وDRF يمرر QuerySet عند many=True، فوقع
الطلب بـ 500 وبقيت قائمة اختيار الحساب فارغة في الشاشات.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.tests import make_company
from accounting.tests import seed_default_chart
from core.services import create_company_with_setup


class AccountsListTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_list_returns_200_for_normal_user(self):
        res = self.client.get(f"/api/accounting/accounts/?company={self.company.pk}")
        self.assertEqual(res.status_code, 200, res.content[:300])
        rows = res.json()
        self.assertTrue(rows)
        expected = set(
            ChartOfAccount.objects.filter(company=self.company).values_list("id", flat=True)
        )
        got = {row["id"] for row in rows}
        self.assertEqual(got, expected)
        self.assertTrue(all(row["company"] == self.company.pk for row in rows))

    def test_list_excludes_other_companies(self):
        other = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other)
        other_ids = set(
            ChartOfAccount.objects.filter(company=other).values_list("id", flat=True)
        )
        self.assertTrue(other_ids)
        res = self.client.get(f"/api/accounting/accounts/?company={self.company.pk}")
        self.assertEqual(res.status_code, 200, res.content[:300])
        got = {row["id"] for row in res.json()}
        self.assertFalse(got & other_ids)

    def test_retrieve_single_account_still_works(self):
        acc = ChartOfAccount.objects.filter(company=self.company).first()
        res = self.client.get(f"/api/accounting/accounts/{acc.pk}/")
        self.assertEqual(res.status_code, 200, res.content[:300])
        self.assertEqual(res.json()["id"], acc.pk)
