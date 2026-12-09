"""BG-04: توثيق خدمة الموازنة يطابق سلوك الترحيل الفعلي.

كانت الوثيقة تقول إن تجاوز الموازنة «لا يمنع الترحيل أبدًا»، بينما
`accounting.services.post_journal` يرفض القيد بـ
`BudgetOverrunConfirmationRequired` حتى تأكيد صريح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

import budgets.services as budgets_services
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year


class BudgetDocstringTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, datetime.date.today().year)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def test_docstring_matches_posting_behaviour(self):
        doc = budgets_services.__doc__ or ""
        self.assertIn("BudgetOverrunConfirmationRequired", doc)
        self.assertIn("confirm_budget_overrun", doc)
        self.assertIn("X-CONFIRM-BUDGET-OVERRUN", doc)
        self.assertNotIn("لا يمنع الترحيل", doc)

    def test_overrun_blocks_posting_until_confirmed(self):
        # الدليل السلوكي على ما تقوله الوثيقة: بلا تأكيد لا يُرحَّل شيء.
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("100")
        )
        with self.assertRaises(BudgetOverrunConfirmationRequired):
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.fy.start_date.year, 1, 15),
                description="مصروف فوق الموازنة",
                lines=[
                    {"account": self.expense, "debit": Decimal("250"), "credit": Decimal("0")},
                    {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("250")},
                ],
                confirm_negative_treasury=True,
            )
