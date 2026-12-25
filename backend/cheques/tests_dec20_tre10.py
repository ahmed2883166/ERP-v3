"""TRE-10 (منخفض): التاريخ التجاري للشيك منفصل عن وقت الإدخال.

cleared_at/bounced_at وقت إدخال، والتاريخ التجاري في cleared_date/
bounced_date. وإعادة الإيداع بعد الارتداد لا تكتب فوق تاريخ أول إيداع.
"""

import datetime

from decimal import Decimal

from cheques.models import Cheque
from cheques.services import bounce_cheque, clear_cheque, create_cheque, deposit_cheque

from .tests import ChequeTests


class ChequeBusinessDateTests(ChequeTests):
    def _old_cheque(self, number):
        """شيك صادر قبل شهرين: تسمح تواريخه الماضية بإجراءات مؤرخة سابقًا."""
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=60),
            due_date=self.today - datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def test_clearance_keeps_the_business_date(self):
        cheque = self._old_cheque("CH-DATE")
        business_day = self.today - datetime.timedelta(days=5)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=business_day)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.cleared_date, business_day)
        self.assertIsNotNone(cheque.cleared_at)

    def test_bounce_keeps_the_business_date(self):
        cheque = self._old_cheque("CH-BOUNCE")
        business_day = self.today - datetime.timedelta(days=3)
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ", bounce_date=business_day)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertEqual(cheque.bounced_date, business_day)

    def test_second_deposit_does_not_overwrite_first_deposit_date(self):
        cheque = self._old_cheque("CH-DEP")
        first = self.today - datetime.timedelta(days=50)
        deposit_cheque(cheque, user=self.user, deposit_date=first)
        cheque.refresh_from_db()
        self.assertEqual(cheque.first_deposit_date, first)
        bounce_cheque(cheque, user=self.user, reason="مرتجع", bounce_date=self.today - datetime.timedelta(days=10))
        second = self.today - datetime.timedelta(days=2)
        deposit_cheque(cheque, user=self.user, deposit_date=second)
        cheque.refresh_from_db()
        self.assertEqual(cheque.deposit_date, second)
        self.assertEqual(cheque.first_deposit_date, first)
