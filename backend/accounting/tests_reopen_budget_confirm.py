"""بندا 38 و19 — إعادة فتح سنة مالية: معاملتها الخاصة وتأكيد تجاوز الموازنة.

38: `reopen_fiscal_year` كانت ترفع `TransactionManagementError` عند أي
استدعاء بلا معاملة محيطة (أمر إداري/سكربت)، لأن `select_for_update` لا
يعمل خارج معاملة. من الواجهة كان يمر لأن `ATOMIC_REQUESTS=True` فقط.

19: عكس قيد الإقفال قد يمرّ على بند موازنة معتمد، وكان `reverse_journal`
بلا معامل تأكيد فيتوقف المسار كله بلا مخرج.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase, TransactionTestCase

from accounting.closing import reopen_fiscal_year
from accounting.models import FiscalYear
from accounting.services import get_account, post_journal, reverse_journal
from core.services import create_company_with_setup
from retail.tests import make_company


class _StopReversal(Exception):
    """إيقاف العكس بعد التقاط وسيطات post_journal."""


def _stop(**kwargs):
    raise _StopReversal(kwargs)


class ReopenOutsideTransactionTests(TransactionTestCase):
    """بلا معاملة محيطة: الدالة تفتح معاملتها بنفسها."""

    def test_reopen_runs_inside_its_own_transaction(self):
        company = create_company_with_setup(name="شركة إعادة الفتح خارج معاملة")
        fiscal_year = FiscalYear.objects.filter(company=company).first()
        self.assertIsNotNone(fiscal_year)

        # قبل الإصلاح: TransactionManagementError من select_for_update.
        # بعده: تصل الدالة إلى حكمها المنطقي (السنة غير مقفلة).
        with self.assertRaisesMessage(ValueError, "ليست مقفلة"):
            reopen_fiscal_year(company, fiscal_year)


class ReversalBudgetConfirmForwardingTests(TestCase):
    def _posted_entry(self):
        company, _branch, user = make_company()
        entry = post_journal(
            company=company,
            entry_date=datetime.date(2025, 5, 1),
            description="قيد اختبار تأكيد الموازنة",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100")},
                {"account": get_account(company, "4100"), "credit": Decimal("100")},
            ],
            created_by=user,
        )
        return entry, user

    def test_confirm_flag_is_forwarded_to_post_journal(self):
        entry, user = self._posted_entry()
        with mock.patch("accounting.services.post_journal", side_effect=_stop):
            with self.assertRaises(_StopReversal) as caught:
                reverse_journal(entry, created_by=user, confirm_budget_overrun=True)
        captured = caught.exception.args[0]
        self.assertTrue(captured["confirm_budget_overrun"])
        self.assertEqual(captured["reversal_of"], entry)

    def test_default_stays_none_so_the_409_flow_keeps_asking(self):
        entry, user = self._posted_entry()
        with mock.patch("accounting.services.post_journal", side_effect=_stop):
            with self.assertRaises(_StopReversal) as caught:
                reverse_journal(entry, created_by=user)
        captured = caught.exception.args[0]
        self.assertIsNone(captured["confirm_budget_overrun"])
