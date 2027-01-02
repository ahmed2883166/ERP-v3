"""احتياطي تصنيف الحسابات في قائمة الدخل — قرار ٢ يناير.

الشركات القديمة قد تحمل حساب إيراد 4xxx مصنّفًا على غير «إيراد»، أو حساب
تكلفة 5xxx غير مدرج في مجموعات التكلفة. النتيجة كانت قائمة دخل تعرض «مجمل
الربح» وحده بلا سطر إيراد ولا تكلفة. الاحتياطي يعمل بالكود للحسابات
المصنّفة غلط فقط، ويُعلَن في `classification_warnings` حتى لا تختفي المشكلة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, get_or_create_account, post_journal
from core.services import create_fiscal_year
from reports.services import income_statement
from reports.tests import make_company


class IncomeStatementClassificationFallbackTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2024)
        self.day = datetime.date(2024, 6, 15)

    def _journal(self, debit_code, credit_code, amount):
        return post_journal(
            company=self.company,
            entry_date=self.day,
            description="قيد اختبار تصنيف",
            lines=[
                {"account": get_or_create_account(self.company, debit_code), "debit": amount, "credit": 0},
                {"account": get_or_create_account(self.company, credit_code), "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _report(self):
        return income_statement(self.company, datetime.date(2024, 1, 1), datetime.date(2024, 12, 31))

    def test_misclassified_revenue_account_still_shows_as_revenue(self):
        account = get_account(self.company, "4000")
        account.kind = "expense"
        account.save(update_fields=["kind"])
        self._journal("1000", "4000", 5000)
        report = self._report()
        self.assertEqual(Decimal(report["revenue"]), Decimal("5000.00"))
        codes = [w["code"] for w in report["classification_warnings"]]
        self.assertIn("4000", codes)
        # ما اتحسبش مصروفًا كمان (بلا ازدواج)
        self.assertEqual(Decimal(report["net_income"]), Decimal("5000.00"))

    def test_cost_account_outside_the_registry_is_treated_as_cogs(self):
        # 5010: كود تكلفة فرعي غير مدرج في COGS_CODES (دليل الشركة ما بيعرفهوش)
        from accounting.models import ChartOfAccount

        parent = get_account(self.company, "5000")
        ChartOfAccount.objects.create(
            company=self.company,
            code="5010",
            name_ar="تكلفة مبيعات فرعية",
            kind="expense",
            parent=parent,
        )
        self._journal("1000", "4000", 8000)
        self._journal("5010", "1000", 3000)
        report = self._report()
        self.assertEqual(Decimal(report["cogs"]), Decimal("3000.00"))
        self.assertEqual(Decimal(report["gross_profit"]), Decimal("5000.00"))
        self.assertEqual(Decimal(report["net_income"]), Decimal("5000.00"))
        self.assertIn("5010", [w["code"] for w in report["classification_warnings"]])

    def test_variance_and_stock_difference_accounts_stay_out_of_cogs(self):
        self._journal("1000", "4000", 8000)
        self._journal("5100", "1000", 500)
        self._journal("5200", "1000", 200)
        report = self._report()
        self.assertEqual(Decimal(report["cogs"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["net_income"]), Decimal("7300.00"))

    def test_correctly_classified_accounts_raise_no_warning(self):
        self._journal("1000", "4000", 1000)
        self._journal("5000", "1000", 400)
        report = self._report()
        self.assertEqual(report["classification_warnings"], [])
        self.assertEqual(Decimal(report["revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["cogs"]), Decimal("400.00"))
