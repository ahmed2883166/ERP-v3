"""1240 أعمال تحت التنفيذ، 1210 بضاعة مسلّمة لم تُفوتر، 1310/2300 محجوزات.

مسارات الخدمات والمبيعات والمقاولات كانت تستدعي الأكواد أو تُنشئها في دليل
الشركة. الشركة هنا بدليل مختلف لكل كود والربط على الأكواد الجديدة.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    delivered_not_invoiced_account,
    retention_payable_account,
    retention_receivable_account,
    seed_default_chart,
    work_in_progress_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"1240": "9240", "1210": "9210", "1310": "9311", "2300": "9300"}
FIELDS = {
    "work_in_progress_account": "9240",
    "delivered_not_invoiced_account": "9210",
    "retention_receivable_account": "9311",
    "retention_payable_account": "9300",
}


class WipRetentionLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        for old, new in RENAME.items():
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
        if link:
            row = accounting_settings(company)
            for field, code in FIELDS.items():
                setattr(row, field, ChartOfAccount.objects.get(company=company, code=code))
            row.save(update_fields=list(FIELDS))
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(
                **{field: None for field in FIELDS}
            )
        return company

    def test_linked_accounts_win_over_default_codes(self):
        company = self._company()
        self.assertEqual(work_in_progress_account(company).code, "9240")
        self.assertEqual(delivered_not_invoiced_account(company).code, "9210")
        self.assertEqual(retention_receivable_account(company).code, "9311")
        self.assertEqual(retention_payable_account(company).code, "9300")

    def test_contracting_accounts_map_uses_the_links(self):
        from contracting.services import _accounts

        company = self._company()
        accounts = _accounts(company)
        self.assertEqual(accounts["retention_receivable"].code, "9311")
        self.assertEqual(accounts["retention_payable"].code, "9300")
        codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertFalse(codes & set(RENAME))

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            work_in_progress_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1240").exists())

    def test_chart_seed_links_all_four_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(work_in_progress_account(company).code, "1240")
        self.assertEqual(delivered_not_invoiced_account(company).code, "1210")
        self.assertEqual(retention_receivable_account(company).code, "1310")
        self.assertEqual(retention_payable_account(company).code, "2300")
