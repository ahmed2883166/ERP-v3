"""ذرّية خدمات صندوق النثريات في وضع التشغيل الحقيقي (autocommit).

TestCase العادي يلفّ كل اختبار بمعاملة، فيخفي خطأ
TransactionManagementError الذي يظهر لو استُخدم select_for_update()
خارج معاملة. هذه الاختبارات TransactionTestCase: لا معاملة محيطة،
فأي خدمة بلا @transaction.atomic ستفشل هنا كما تفشل في الإنتاج.
كما تتحقق أن فشل خطوة متأخرة يرجع بكل الخطوات السابقة (التمويل
قبل إنشاء سجل الصندوق، القيد قبل سجل المصروف، نقل الأمانة).
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from core.services import create_fiscal_year
from hr.models import Employee
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from petty_cash.models import PettyCashCustodianHandover, PettyCashExpense, PettyCashFund
from petty_cash.services import add_expense, create_fund, handover_fund
from petty_cash.tests import gl_balance, make_company


class PettyCashAtomicityTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2027)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الخزينة",
        )
        self.emp = self._employee("E001")
        self.emp2 = self._employee("E002")

    def _employee(self, code):
        return Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
        )

    def _create_fund(self, code="PC-01"):
        return create_fund(
            company=self.company,
            name="صندوق المكتب",
            code=code,
            custodian=self.emp,
            approved_amount="10000",
            initial_funding_amount="10000",
            funding_treasury_account=self.cash,
            funding_date=datetime.date(2026, 1, 5),
            created_by=self.user,
        )

    def test_expense_and_handover_run_in_autocommit(self):
        # لا معاملة محيطة: select_for_update بلا atomic كان سيرفع
        # TransactionManagementError هنا.
        self.assertFalse(connection.in_atomic_block)
        fund = self._create_fund()
        self.assertFalse(connection.in_atomic_block)

        expense = add_expense(
            fund,
            expense_account=get_account(self.company, "6000"),
            amount="2500",
            description="قرطاسية",
            receipt_ref="إيصال 1",
            expense_date=datetime.date(2026, 1, 10),
            created_by=self.user,
        )
        self.assertEqual(expense.amount, Decimal("2500"))
        fund.refresh_from_db()
        self.assertEqual(fund.current_balance, Decimal("7500"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("7500"))

        self.assertFalse(connection.in_atomic_block)
        handover = handover_fund(
            fund,
            to_employee=self.emp2,
            counted_amount="7500",
            handover_date=datetime.date(2026, 1, 28),
            created_by=self.user,
        )
        self.assertEqual(handover.difference, Decimal("0"))
        fund.refresh_from_db()
        self.assertEqual(fund.custodian_id, self.emp2.pk)

    def test_create_fund_rolls_back_funding_when_fund_record_fails(self):
        txns_before = TreasuryTransaction.objects.count()
        journals_before = JournalEntry.objects.count()
        with (
            mock.patch.object(PettyCashFund.objects, "create", side_effect=RuntimeError("فشل إنشاء سجل الصندوق")),
            self.assertRaises(RuntimeError),
        ):
            self._create_fund()
        # حركة التمويل وقيدها رجعا معًا: لا صندوق ولا صرف خزينة يتيم.
        self.assertEqual(PettyCashFund.objects.count(), 0)
        self.assertEqual(TreasuryTransaction.objects.count(), txns_before)
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("0"))

    def test_add_expense_rolls_back_journal_on_late_failure(self):
        fund = self._create_fund()
        journals_before = JournalEntry.objects.count()
        with (
            mock.patch("petty_cash.services.log_action", side_effect=RuntimeError("فشل متأخر")),
            self.assertRaises(RuntimeError),
        ):
            add_expense(
                fund,
                expense_account=get_account(self.company, "6000"),
                amount="2500",
                description="قرطاسية",
                receipt_ref="إيصال 1",
                expense_date=datetime.date(2026, 1, 10),
                created_by=self.user,
            )
        self.assertEqual(PettyCashExpense.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        fund.refresh_from_db()
        self.assertEqual(fund.current_balance, Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("10000"))

    def test_handover_rolls_back_custody_on_late_failure(self):
        fund = self._create_fund()
        with (
            mock.patch("petty_cash.services.log_action", side_effect=RuntimeError("فشل متأخر")),
            self.assertRaises(RuntimeError),
        ):
            handover_fund(
                fund,
                to_employee=self.emp2,
                counted_amount="10000",
                handover_date=datetime.date(2026, 1, 28),
                created_by=self.user,
            )
        self.assertEqual(PettyCashCustodianHandover.objects.count(), 0)
        fund.refresh_from_db()
        self.assertEqual(fund.custodian_id, self.emp.pk)
