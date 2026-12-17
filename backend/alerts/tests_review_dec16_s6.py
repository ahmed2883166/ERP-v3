"""مراجعة 16 ديسمبر — القسم 6، البند 8 (80): تنبيهات أقساط الاستحقاق
كانت تُجمع لكل الشركة بلا شرط فرع، فيرى مستخدم فرع وصف ومبلغ قسط
فرع آخر. الإصلاح: نطاق القسط = نطاق الاستحقاق الأب (فرع الطلب أو بلا فرع).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from accruals.services import record_accrual, set_accrual_installments
from alerts.services import collect_alerts
from core.models import Branch
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import seed_default_roles


class AccrualInstallmentBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة أقساط", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        self.today = datetime.date(2025, 6, 1)
        self.expense = get_account(self.company, "6000")

    def _installment_accrual(self, branch, description, due):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("1000"),
            description=description,
            due_date=due,
            record_date=datetime.date(2025, 1, 5),
            branch=branch,
        )
        set_accrual_installments(accrual, [{"due_date": due, "amount": Decimal("1000")}])
        return accrual

    def _installment_titles(self, alerts):
        return " ".join(
            f"{a['title']} {a['detail']}" for a in alerts["alerts"] if a["kind"].startswith("accrual_installment")
        )

    def test_installment_alerts_are_limited_to_the_requested_branch(self):
        self._installment_accrual(self.branch, "قسط فرعي", datetime.date(2025, 5, 1))
        self._installment_accrual(self.other, "قسط فرع آخر", datetime.date(2025, 5, 1))
        text = self._installment_titles(collect_alerts(self.company, branch=self.branch, today=self.today))
        self.assertIn("قسط فرعي", text)
        self.assertNotIn("قسط فرع آخر", text)

    def test_installment_alerts_without_branch_cover_the_company(self):
        self._installment_accrual(self.branch, "قسط فرعي", datetime.date(2025, 5, 1))
        self._installment_accrual(self.other, "قسط فرع آخر", datetime.date(2025, 5, 1))
        text = self._installment_titles(collect_alerts(self.company, today=self.today))
        self.assertIn("قسط فرعي", text)
        self.assertIn("قسط فرع آخر", text)

    def test_installment_alerts_keep_company_wide_accruals_for_branch_user(self):
        self._installment_accrual(None, "قسط بلا فرع", datetime.date(2025, 5, 1))
        text = self._installment_titles(collect_alerts(self.company, branch=self.branch, today=self.today))
        self.assertIn("قسط بلا فرع", text)
