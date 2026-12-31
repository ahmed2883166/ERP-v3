"""مجموعات القوائم والتدفق النقدي من شجرة الشركة لا من أكواد مكتوبة.

الترحيل محلول، لكن مجموعات التصنيف في التقارير كانت قوائم أكواد ثابتة:
شركة بأكواد مختلفة يخرج حساب مخزونها أو ذممها أو مستحقاتها من مجموعته
فيتغيّر رقم التدفق النقدي ورأس المال العامل.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class StatementGroupsFromChartTests(TestCase):
    def _company(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        row = accounting_settings(company)
        pairs = [
            ("1200", "9430", "inventory_account"),
            ("1100", "9110", "customer_control_account"),
            ("2000", "9200", "supplier_control_account"),
            ("2140", "9400", "customer_advance_account"),
        ]
        for old, new, field in pairs:
            if not hasattr(row, field):
                self.skipTest(f"الحقل {field} غير موجود في هذه النسخة — يُختبر بعد دمج باتش الربط")
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
            setattr(row, field, ChartOfAccount.objects.get(company=company, code=new))
            row.save(update_fields=[field])
        return company

    def _groups(self, company):
        from reports.services import _working_capital_groups

        return {
            key: (set(assets), set(liabilities))
            for key, _label, assets, liabilities in _working_capital_groups(company)
        }

    def test_default_chart_keeps_the_standard_groups(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        groups = self._groups(company)
        self.assertIn("1200", groups["inventory"][0])
        self.assertIn("1100", groups["receivables"][0])
        self.assertIn("2000", groups["payables"][1])
        self.assertIn("2140", groups["advances"][1])

    def test_custom_chart_groups_follow_the_linked_trees(self):
        company = self._company()
        groups = self._groups(company)
        self.assertIn("9430", groups["inventory"][0])
        self.assertNotIn("1200", groups["inventory"][0])
        self.assertIn("9110", groups["receivables"][0])
        self.assertIn("9200", groups["payables"][1])
        self.assertIn("9400", groups["advances"][1])

    def test_subaccount_under_a_linked_root_joins_the_group(self):
        """حساب فرعي تحت الجذر المربوط يدخل المجموعة ولو كوده مختلف تمامًا."""
        company = self._company()
        parent = ChartOfAccount.objects.get(company=company, code="9430")
        ChartOfAccount.objects.create(
            company=company,
            code="9431",
            name_ar="مخزون مواد طبية",
            kind=ChartOfAccount.Kind.ASSET,
            parent=parent,
        )
        self.assertIn("9431", self._groups(company)["inventory"][0])
