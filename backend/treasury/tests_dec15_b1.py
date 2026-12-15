"""مراجعة 15/12 — B1: عكس حركة خزينة تخص مستندًا تشغيليًا (عهدة/نثريات/عملة).

الثغرة: صرف العهدة يمرّ بحركة صرف خزينة. عكس الحركة من شاشة الخزينة
(أو من دفتر اليومية) كان يعيد النقد للرصيد ويعكس القيد، ويترك العهدة
OPEN — فيعكسها المستخدم من شاشة العهد فيُنشأ قبض ثانٍ: المبلغ يعود
للخزينة مرتين. نفس الشيء في تسوية النثريات ومستند العملة الأجنبية.

الإصلاح: الحركة الناتجة عن مستند تُعكس من شاشة مستندها وحدها؛
reverse_journal و reverse_treasury_transaction يرفضانها برسالة تسمّي
الشاشة الصحيحة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, reverse_journal
from hr.models import Employee
from modules.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from custody.services import issue_custody, reverse_issue
from petty_cash.services import create_fund, settle_fund


class TreasuryReversalOfDocumentTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق اختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("10000"),
            transaction_date=self.today,
            description="تمويل الصندوق",
            created_by=self.admin,
        )
        self.cash.refresh_from_db()
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-B1",
            full_name_ar="موظف عهدة",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )

    def _custody(self):
        return issue_custody(
            company=self.company,
            employee=self.employee,
            amount=Decimal("500"),
            purpose="مصروفات تشغيل",
            treasury_account=self.cash,
            issue_date=self.today,
            created_by=self.admin,
        )

    def test_reversing_custody_issue_transaction_from_treasury_is_refused(self):
        custody = self._custody()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9500.00"))
        with self.assertRaises(ValueError):
            reverse_treasury_transaction(custody.issue_transaction, created_by=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9500.00"))
        custody.refresh_from_db()
        self.assertEqual(custody.status, "OPEN")

    def test_reversing_custody_issue_journal_from_journal_screen_is_refused(self):
        custody = self._custody()
        with self.assertRaises(ValueError):
            reverse_journal(custody.issue_journal, created_by=self.admin)

    def test_custody_reverse_from_its_screen_refunds_once(self):
        custody = self._custody()
        reverse_issue(custody.pk, actor=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))

    def test_reversing_petty_cash_settlement_transaction_is_refused(self):
        fund = create_fund(
            company=self.company,
            name="نثريات اختبار",
            code="PC-B1",
            custodian=self.employee,
            approved_amount=Decimal("1000"),
            initial_funding_amount=Decimal("1000"),
            funding_treasury_account=self.cash,
            created_by=self.admin,
        )
        # صرف يفرّغ الصندوق جزئيًا حتى تصحّ إعادة التعبئة.
        from petty_cash.services import add_expense

        add_expense(
            fund,
            expense_date=self.today,
            description="مصروف",
            expense_account=get_account(self.company, "6100"),
            amount=Decimal("300"),
            receipt_ref="R-B1",
            created_by=self.admin,
        )
        settlement = settle_fund(fund, treasury_account=self.cash, created_by=self.admin)
        with self.assertRaises(ValueError):
            reverse_treasury_transaction(settlement.transaction, created_by=self.admin)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, "POSTED")


class TreasuryFxCurrencyMismatchTests(TestCase):
    """B7: مستند حركة بعملة أجنبية على حساب بعملة أخرى."""

    def setUp(self):
        from core.models import Currency

        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        self.eur, _ = Currency.objects.get_or_create(code="EUR", defaults={"name_ar": "يورو"})
        self.usd_account = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
            currency=self.usd,
        )

    def test_fx_document_with_other_currency_is_refused(self):
        from treasury.services import create_treasury_fx

        with self.assertRaises(ValueError):
            create_treasury_fx(
                company=self.company,
                treasury_account=self.usd_account,
                kind=TreasuryTransaction.Kind.RECEIPT,
                currency=self.eur,
                amount_fc=Decimal("100"),
                exchange_rate=Decimal("50"),
                transaction_date=datetime.date.today(),
                counterpart_account=get_account(self.company, "1100"),
                created_by=self.admin,
            )

    def test_fx_document_with_matching_currency_is_allowed(self):
        from treasury.services import create_treasury_fx

        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.usd_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            currency=self.usd,
            amount_fc=Decimal("100"),
            exchange_rate=Decimal("50"),
            transaction_date=datetime.date.today(),
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.admin,
        )
        self.assertEqual(doc.currency_id, self.usd.pk)
