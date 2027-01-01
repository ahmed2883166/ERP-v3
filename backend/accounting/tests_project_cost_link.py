"""تكاليف المشاريع (6300): من الربط لا من كود محفور.

الصرفية والمصروف المباشر وإتلاف المواد على مشروع ودفعة مقاول باطن بلا
شهادة كانت تفتح التكلفة على 6300 مباشرة أو تُنشئه في دليل الشركة. الشركة
هنا بدليل مختلف (6300 ← 9630) والربط عليه.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, project_cost_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class ProjectCostLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="6300").update(code="9630")
        row = accounting_settings(company)
        if link:
            row.project_cost_account = ChartOfAccount.objects.get(company=company, code="9630")
            row.save(update_fields=["project_cost_account"])
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(project_cost_account=None)
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(project_cost_account(company).code, "9630")

    def test_contracting_accounts_map_uses_the_link(self):
        from contracting.services import _accounts

        company = self._company()
        self.assertEqual(_accounts(company)["project_cost"].code, "9630")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="6300").exists())

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            project_cost_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="6300").exists())

    def test_chart_seed_links_the_account_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(project_cost_account(company).code, "6300")
