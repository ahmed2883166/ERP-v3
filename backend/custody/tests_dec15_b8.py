"""مراجعة 15/12 — B8: تسوية عهدة بتاريخ أقدم من صرفها (أو مستقبلي).

تسوية بتاريخ قبل الصرف تُرحّل المصروفات قبل وجود النقد في 1160 فيصير
الحساب دائنًا بلا عهدة، ويُقارن المرتجع برصيد لم يُصرف بعد.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from accounting.services import get_account
from hr.models import Employee
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from custody.services import issue_custody, settle_custody


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodySettlementDateTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="تمويل",
            created_by=self.admin,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-C8",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.custody = issue_custody(
            company=self.company,
            employee=self.employee,
            amount=Decimal("1000"),
            purpose="مصروفات",
            treasury_account=self.cash,
            issue_date=self.today,
            created_by=self.admin,
        )

    def _settle(self, day):
        return settle_custody(
            self.custody,
            lines=[
                {"expense_account": get_account(self.company, "6100"), "amount": Decimal("100"), "receipt_ref": "R1"}
            ],
            settlement_date=day,
            created_by=self.admin,
        )

    def test_settlement_before_issue_date_is_refused(self):
        with self.assertRaises(ValidationError):
            self._settle(self.today - datetime.timedelta(days=1))

    def test_settlement_on_issue_date_is_allowed(self):
        settlement = self._settle(self.today)
        self.assertEqual(settlement.status, "POSTED")
