"""بند ٨ (٢) — فرق صرف تحصيل الشيك الأجنبي على حسابه لا على الصندوق.

الشيك بقى يُسجَّل بعملته وسعر يومه (بند ٣٣)، لكن التحصيل كان يمرّ بقيمته
الدفترية دائمًا: شيك 1,000$ سُجّل بسعر 31 (31,000) وحُصّل بسعر 32 (32,000)
كان البنك يستقبل 31,000 فقط، والـ1,000 فرق الصرف تختفي. الآن سعر يوم
التحصيل يُدخل، والفرق يُرحَّل على 4710/5710 فروق عملة محققة، والبنك يستقبل
ما دخل فعلًا، ويُعكس الفرق مع عكس التحصيل/الارتداد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque, reverse_cheque_clearance
from core.services import create_fiscal_year, get_or_create_currency
from modules.tests import make_company
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount


class ChequeClearanceFxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.usd = get_or_create_currency("USD")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل دولار", opening_balance=0)

    def setUp(self):
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )

    def _cheque(self, rate="31", amount_fc="1000"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-FX-9",
            bank_name="بنك مصر",
            amount=Decimal("31000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocate_to_balance=True,
            currency=self.usd,
            exchange_rate=Decimal(rate),
            amount_fc=Decimal(amount_fc),
        )

    def test_gain_posts_to_realized_fx_account_not_the_box(self):
        cheque = self._cheque()
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clearance_rate=Decimal("32"))
        cheque.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(cheque.clearance_rate, Decimal("32.000000"))
        self.assertIsNotNone(cheque.clearance_fx_transaction_id)
        # البنك استقبل القيمة الفعلية: 31,000 (الذمة) + 1,000 (فرق الصرف).
        self.assertEqual(self.bank.current_balance, before + Decimal("32000.00"))
        fx = cheque.clearance_fx_transaction
        lines = {line.account.code: (line.debit, line.credit) for line in fx.journal_entry.lines.all()}
        self.assertEqual(lines["4710"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertEqual(lines["1010"], (Decimal("1000.00"), Decimal("0.00")))

    def test_loss_posts_to_loss_account(self):
        cheque = self._cheque()
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clearance_rate=Decimal("30"))
        cheque.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, before + Decimal("30000.00"))
        fx = cheque.clearance_fx_transaction
        lines = {line.account.code: (line.debit, line.credit) for line in fx.journal_entry.lines.all()}
        self.assertEqual(lines["5710"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(lines["1010"], (Decimal("0.00"), Decimal("1000.00")))

    def test_same_rate_posts_no_fx_entry(self):
        cheque = self._cheque()
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.clearance_fx_transaction_id)

    def test_reversing_the_clearance_reverses_the_fx_entry_too(self):
        cheque = self._cheque()
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clearance_rate=Decimal("32"))
        cheque.refresh_from_db()
        reverse_cheque_clearance(cheque, user=self.user, reason="سعر التحصيل اتكتب غلط")
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, before)

    def test_rate_on_a_local_cheque_is_rejected(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-LOC-1",
            bank_name="بنك مصر",
            amount=Decimal("5000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocate_to_balance=True,
        )
        with self.assertRaises(ValueError):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clearance_rate=Decimal("32"))
