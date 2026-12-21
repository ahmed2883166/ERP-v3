"""عكس قيد تسوية إقرار القيمة المضافة يفتح الإقرار للتسوية من جديد.

التسوية تُخرج نقدية الخزينة وتُقفل الالتزام وتضع settlement_entry على
الإقرار. عكسُ ذلك القيد من شاشة القيود يردّ النقدية ويردّ الالتزام في
الدليل، فيجب أن يرجع الإقرار «غير مسوّى» فيُسوَّى مرة أخرى؛ وإلا بقي
الإقرار مقفولًا على تسوية معكوسة.
"""

from decimal import Decimal

from django.test import TestCase

from tax.models import VatReturn
from tax.services import create_vat_return, reverse_vat_settlement, settle_vat_return, submit_vat_return
from tax import tests as tax_tests
from treasury.models import TreasuryAccount


class VatSettlementReversalTests(TestCase):
    """يعيد استخدام تهيئة اختبارات الإقرار بلا إعادة تشغيل اختباراتها."""

    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _submitted(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        return vat

    def test_reversing_settlement_entry_allows_settling_again(self):
        vat = self._submitted()
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        settle_vat_return(
            vat, treasury_account=self.cash, settlement_date=self.month_end, user=self.user, allow_credit_refund=True
        )
        vat.refresh_from_db()
        first_settlement = vat.settlement_entry
        self.assertIsNotNone(first_settlement)
        balance_settled = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        self.assertEqual(balance_settled - balance_before, Decimal("140.00"))

        # عكس التسوية من مسارها: النقدية ترجع، فالالتزام رجع أيضًا، ويجب
        # أن يرجع الإقرار قابلًا للتسوية.
        reverse_vat_settlement(vat, user=self.user)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        # العكس يفتح الإقرار من جديد: الحالة ترجع SUBMITTED بعد REFUND.
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before)

        settle_vat_return(
            vat, treasury_account=self.cash, settlement_date=self.month_end, user=self.user, allow_credit_refund=True
        )
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertNotEqual(vat.settlement_entry_id, first_settlement.pk)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_settled)
        # التسوية الثانية استرداد كامل للرصيد الدائن (١٤٠)، فالحالة
        # المشتقة REFUND لا SUBMITTED (قاعدة tests_dec20_vat_credit_refund:
        # REFUND عند استرداد الرصيد كاملًا، وSUBMITTED ما دام باقٍ).
        self.assertEqual(VatReturn.objects.get(pk=vat.pk).status, VatReturn.Status.REFUND)
