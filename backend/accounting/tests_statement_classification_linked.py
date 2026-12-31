"""تصنيف أقسام القائمة: شجرة الحساب المربوط تدخل قسمها.

`_account_section_map` يصنّف كل حساب لقسم (تشغيلي/استثماري/تمويلي) من
`statement_class` ثم من سلاسل الأكواد القياسية. شركة تربط حساب الرصيد
الافتتاحي بكود مختلف كانت حقوق ملكيتها تسقط في «تشغيلي».
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class StatementClassificationLinkedTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="3100").update(code="9310")
        if link:
            row = accounting_settings(company)
            if not hasattr(row, "opening_equity_account"):
                self.skipTest("الحقل opening_equity_account غير موجود — يُختبر بعد دمج باتش الربط")
            row.opening_equity_account = ChartOfAccount.objects.get(company=company, code="9310")
            row.save(update_fields=["opening_equity_account"])
        return company

    def test_linked_equity_account_is_classified_financing(self):
        from reports.services import _account_section_map

        company = self._company()
        # حساب قديم بلا تصنيف صريح (كما في هجرة 0026): الحكم من الشجرة.
        ChartOfAccount.objects.filter(company=company, code="9310").update(
            statement_class=None, statement_class_estimated=False
        )
        sections = _account_section_map(company)
        self.assertEqual(sections.get("9310"), "financing")

    def test_default_chart_keeps_equity_financing(self):
        from reports.services import _account_section_map

        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="3100").update(
            statement_class=None, statement_class_estimated=False
        )
        self.assertEqual(_account_section_map(company).get("3100"), "financing")
