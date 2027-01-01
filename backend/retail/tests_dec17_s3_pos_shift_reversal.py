"""بندا ٣/٥ و٣/٧ من تقرير ١٧ ديسمبر — عكس نقدي في وردية لاحقة وقراءة تاريخ الدرج.

١) عكس قبض/صرف في وردية **لاحقة** يحرّك الدرج في الوردية اللاحقة فقط
   (النقد يعود أو يخرج)، لكن الإغلاق لم يكن يحتسب أثر العكس عليها:
   قبض 500 عُكس لاحقًا ⇒ فرق درج وهمي ‎-500، وصرف 500 عُكس لاحقًا ⇒
   +500. وفي المقابل كان استثناء الحركة الأصلية مبنيًا على **كل** تاريخ
   الشركة: وردية أُغلقت بعد عكس حركتها كانت تُسقط الصرف الأصلي من متوقعها
   فيظهر +500 وهمي أيضًا.
٢) قراءة قيود العكس كانت بلا حدّ زمني — كل تاريخ الشركة في كل إغلاق وردية.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_or_create_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession
from retail.services import close_pos_session
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from django.contrib.auth import get_user_model

User = get_user_model()


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PosShiftReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.cash.refresh_from_db()

    def _session(self, opening):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal(opening),
        )

    def _txn(self, kind, amount):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=kind,
            amount=Decimal(amount),
            transaction_date=self.today,
            description="حركة درج",
            counterpart_account=get_or_create_account(
                self.company, "5200" if kind == TreasuryTransaction.Kind.PAYMENT else "4200"
            ),
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_receipt_reversed_in_a_later_shift_is_not_a_fake_shortage(self):
        first = self._session("1000")
        receipt = self._txn(TreasuryTransaction.Kind.RECEIPT, "500")
        close_pos_session(first, counted_cash=Decimal("1500"), closed_by=self.user)
        first.refresh_from_db()
        self.assertEqual(first.cash_difference, Decimal("0.00"))

        second = self._session("1500")
        reverse_treasury_transaction(receipt, created_by=self.user)
        # النقد خرج من الدرج بالعكس: المعدود 1,000 لا 1,500.
        close_pos_session(second, counted_cash=Decimal("1000"), closed_by=self.user)
        second.refresh_from_db()
        self.assertEqual(second.expected_cash, Decimal("1000.00"))
        self.assertEqual(second.cash_difference, Decimal("0.00"))

    def test_payment_reversed_in_a_later_shift_is_not_a_fake_surplus(self):
        first = self._session("1000")
        payment = self._txn(TreasuryTransaction.Kind.PAYMENT, "500")
        close_pos_session(first, counted_cash=Decimal("500"), closed_by=self.user)
        first.refresh_from_db()
        self.assertEqual(first.cash_difference, Decimal("0.00"))

        second = self._session("500")
        reverse_treasury_transaction(payment, created_by=self.user)
        # النقد عاد إلى الدرج بالعكس: المعدود 1,000.
        close_pos_session(second, counted_cash=Decimal("1000"), closed_by=self.user)
        second.refresh_from_db()
        self.assertEqual(second.expected_cash, Decimal("1000.00"))
        self.assertEqual(second.cash_difference, Decimal("0.00"))

    def test_payment_reversed_before_the_shift_closed_nets_to_zero(self):
        """عكس داخل زمن الوردية المفتوحة: خرج النقد وعاد قبل العدّ ⇒ صافي صفر."""
        first = self._session("1000")
        payment = self._txn(TreasuryTransaction.Kind.PAYMENT, "500")
        reverse_treasury_transaction(payment, created_by=self.user)
        # الدرج كما فُتح: النقد خرج وعاد، والوردية لم تُغلق بعد.
        close_pos_session(first, counted_cash=Decimal("1000"), closed_by=self.user)
        first.refresh_from_db()
        self.assertEqual(first.expected_cash, Decimal("1000.00"))
        self.assertEqual(first.cash_difference, Decimal("0.00"))

    def test_reversal_lookup_is_bounded_to_the_shift(self):
        """لا مسح لكل تاريخ الشركة: استعلام مصادر العكس محدود بزمن الوردية."""
        session = self._session("1000")
        self._txn(TreasuryTransaction.Kind.PAYMENT, "100")
        with CaptureQueriesContext(connection) as captured:
            close_pos_session(session, counted_cash=Decimal("900"), closed_by=self.user)
        reversal_lookups = [
            query["sql"]
            for query in captured.captured_queries
            if '"accounting_journalentry"."source_id"' in query["sql"]
        ]
        self.assertTrue(reversal_lookups, "لا استعلام لمصادر قيود العكس")
        for sql in reversal_lookups:
            self.assertIn("created_at", sql, f"استعلام عكس بلا حدّ زمني: {sql}")
