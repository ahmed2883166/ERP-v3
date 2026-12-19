"""1155 «عجز عهدة محمَّل على الموظف» داخل تجميعات التقارير (مراجعة 0044).

قبل الإصلاح: الحساب مُنشأ في الدليل ومستخدم في قيود العهدة، لكن أكواد
الأصول في التقارير كانت مثبَّتة يدويًا بلا 1155 — فيظهر في دفتر الأستاذ
ويغيب عن الميزانية والتغير في رأس المال العامل.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from reports.services import (
    ASSET_CODES,
    COGS_CODES,
    CURRENT_ASSET_CODES,
    OTHER_EXPENSE_CODES,
    PROJECT_COST_CODES,
    STD_VARIANCE_CODES,
    STOCK_DIFF_CODES,
    _CFI_WORKING_CAPITAL_GROUPS,
)
from retail.tests import make_company


class ShortageAccountClassificationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()

    def test_shortage_account_is_a_current_asset_in_reports(self):
        self.assertIn("1155", ASSET_CODES)
        self.assertIn("1155", CURRENT_ASSET_CODES)
        # تصنيف واحد فقط: عجز العهدة أصل، لا مصروف في أي مجموعة.
        self.assertNotIn("1155", COGS_CODES | OTHER_EXPENSE_CODES | STOCK_DIFF_CODES)
        self.assertNotIn("1155", STD_VARIANCE_CODES | PROJECT_COST_CODES)

    def test_shortage_account_in_prepaid_working_capital_group(self):
        groups = {key: codes for key, _label, codes, _liab in _CFI_WORKING_CAPITAL_GROUPS}
        self.assertIn("1155", groups["prepaid"])

    def test_balance_sheet_includes_posted_shortage(self):
        """قيد عجز 500: مدين 1155 / دائن إيراد — يدخل في إجمالي الأصول."""
        from reports.services import balance_sheet

        post_journal(
            company=self.company,
            entry_date="2026-03-10",
            description="عجز عهدة",
            lines=[
                {"account": get_account(self.company, "1155"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4210"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.admin,
        )
        sheet = balance_sheet(self.company, as_of_date="2026-03-31")
        self.assertEqual(Decimal(str(sheet["assets"])), Decimal("500"))
