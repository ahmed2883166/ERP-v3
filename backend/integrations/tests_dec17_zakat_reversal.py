"""عكس قيد سداد الزكاة من اليومية (بند ٢/٦ — تقرير ١٧ ديسمبر).

عكس القيد كان يلغي السداد من الدفتر ويردّ رصيد البنك، ويترك الإقرار
«مسددًا» مربوطًا بقيد معكوس بلا مسار لإعادة السداد. العكس يرجّع الإقرار
«معتمدًا» بلا قيد سداد فيُسدَّد من جديد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, reverse_journal
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat
from integrations.tests import make_company
from treasury.models import TreasuryAccount


class ZakatPaymentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.zakat = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("1000000"),
            long_term_liabilities=Decimal("200000"),
            provisions=Decimal("50000"),
            fixed_assets=Decimal("300000"),
            long_term_investments=Decimal("100000"),
            created_by=self.user,
        )
        compute_zakat(self.zakat)
        self.zakat.save()
        approve_zakat(self.zakat, user=self.approver)
        self.zakat.refresh_from_db()
        pay_zakat(self.zakat, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user)
        self.zakat.refresh_from_db()

    def test_reversing_the_payment_journal_reopens_the_return(self):
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        reverse_journal(self.zakat.payment_entry, created_by=self.user)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        self.assertIsNone(self.zakat.payment_entry_id)
        # الرصيد رجع: السداد 21,250 رُدّ إلى البنك.
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("100000"))

    def test_return_can_be_paid_again_after_the_reversal(self):
        reverse_journal(self.zakat.payment_entry, created_by=self.user)
        self.zakat.refresh_from_db()
        pay_zakat(self.zakat, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        self.assertIsNotNone(self.zakat.payment_entry_id)
        # 100,000 − 20,049.44 (الزكاة بالنسبة المحسوبة من أيام الفترة)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("79950.56"))
