"""مراجعة 15/12 — B6/B8: رصيد صندوق النثريات سالب، وتواريخ التسوية.

B6: مصروف مؤرخ قبل جرد/تسوية لاحقة كان يمرّ من فحص رصيد تاريخه ويجعل
الرصيد الحالي سالبًا (1020 مدين بلا نقد)، والإغلاق كان يقبل رصيدًا
سالبًا فيتركه معلقًا بلا صندوق.
B8: تسوية بتاريخ مستقبلي تُرحّل الآن فترفع رصيد اليوم وتخفض ما يلزم
إعادة تعبئته قبل أن يخرج النقد؛ وتسوية/جرد/تسليم بتاريخ مستقبلي أو
قبل عمر الصندوق.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account
from hr.models import Employee
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from petty_cash.services import add_expense, close_fund, count_fund, create_fund, handover_fund, settle_fund


class PettyCashFundBalanceAndDateTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة اختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=self.today,
            description="تمويل",
            created_by=self.admin,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-PC",
            full_name_ar="أمين الصندوق",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.other_employee = Employee.objects.create(
            company=self.company,
            code="E-PC2",
            full_name_ar="أمين آخر",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.fund = create_fund(
            company=self.company,
            name="نثريات",
            code="PC-1",
            custodian=self.employee,
            approved_amount=Decimal("1000"),
            initial_funding_amount=Decimal("1000"),
            funding_treasury_account=self.cash,
            created_by=self.admin,
        )

    def _expense(self, amount, day=None):
        return add_expense(
            self.fund,
            expense_date=day or self.today,
            description="مصروف",
            expense_account=get_account(self.company, "6100"),
            amount=Decimal(str(amount)),
            receipt_ref=f"R-{amount}-{day or self.today}",
            created_by=self.admin,
        )

    def test_backdated_expense_that_makes_current_balance_negative_is_refused(self):
        self._expense("900")
        # جرد اليوم التالي يؤكد عجزًا 100 (النقد 0 والمتوقع 100)
        count_fund(self.fund, counted_amount=Decimal("0"), created_by=self.admin)
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.current_balance, Decimal("0.00"))
        # مصروف مؤرخ أمس (قبل الجرد) رصيد تاريخه كان كافيًا، لكنه يُنزل
        # الرصيد الحالي تحت الصفر فيُرفض.
        with self.assertRaises(ValidationError):
            self._expense("50", day=self.today)
        self.fund.refresh_from_db()
        self.assertGreaterEqual(self.fund.current_balance, Decimal("0"))

    def test_closing_fund_with_negative_balance_is_refused(self):
        # صندوق برصيد سالب: نصنعه بجرد زيادة ثم مصروف قبل تاريخه
        self._expense("300")
        count_fund(self.fund, counted_amount=Decimal("700"), notes="جرد")
        self.fund.refresh_from_db()
        # تعديل مباشر يحاكي بيانات قديمة سالبة (الإصلاح يمنع إنشاءها الآن)
        from petty_cash.models import PettyCashCount

        PettyCashCount.objects.create(
            fund=self.fund,
            company=self.company,
            count_date=self.today - datetime.timedelta(days=1),
            counted_amount=Decimal("0"),
            expected_amount=Decimal("900"),
            difference=Decimal("-900"),
        )
        self.fund.refresh_from_db()
        self.assertLess(self.fund.current_balance, Decimal("0"))
        with self.assertRaises(ValidationError):
            close_fund(self.fund, treasury_account=self.cash, created_by=self.admin)

    def test_future_settlement_date_is_refused(self):
        self._expense("300")
        with self.assertRaises(ValidationError):
            settle_fund(
                self.fund,
                treasury_account=self.cash,
                settlement_date=self.today + datetime.timedelta(days=5),
                created_by=self.admin,
            )
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.current_balance, Decimal("700.00"))

    def test_settlement_before_funding_is_refused(self):
        self._expense("300")
        with self.assertRaises(ValidationError):
            settle_fund(
                self.fund,
                treasury_account=self.cash,
                settlement_date=self.today - datetime.timedelta(days=10),
                created_by=self.admin,
            )

    def test_future_count_date_is_refused(self):
        with self.assertRaises(ValidationError):
            count_fund(self.fund, counted_amount=Decimal("1000"), count_date=self.today + datetime.timedelta(days=2))

    def test_future_handover_date_is_refused(self):
        with self.assertRaises(ValidationError):
            handover_fund(
                self.fund,
                to_employee=self.other_employee,
                counted_amount=Decimal("1000"),
                handover_date=self.today + datetime.timedelta(days=2),
                created_by=self.admin,
            )
