"""دفعة 16 — قرارات أحمد على إقرار القيمة المضافة.

1) الرصيد الدائن آخر الشهر يُرحّل للشهر التالي كرصيد افتتاحي للإقرار،
   ولا يُسترد تلقائيًا عند التسوية.
2) الإقرار يغطي رصيد 2100 الافتتاحي كله — من قيود سابقة أو يدوية — لا
   ضريبة الفواتير داخل الفترة وحدها.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, post_journal
from tax.models import VatReturn
from tax.services import create_vat_return, settle_vat_return, submit_vat_return, vat_preview
from tax.tests import VatReturnTests


def _next_month(day):
    year = day.year + (day.month // 12)
    month = day.month % 12 + 1
    start = datetime.date(year, month, 1)
    end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    return start, end


class VatCarryForwardTests(TestCase):
    """الرصيد الدائن يُرحّل افتتاحيًا، والتسوية الافتراضية لا تسترده."""

    def setUp(self):
        VatReturnTests.setUp(self)

    _post_purchase = VatReturnTests._post_purchase

    def test_credit_balance_is_refused_as_cash_refund_by_default(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        submit_vat_return(vat, user=self.user)
        with self.assertRaisesMessage(ValueError, "رصيد دائن"):
            settle_vat_return(vat, treasury_account=self.cash, settlement_date=self.month_end, user=self.user)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)

    def test_credit_carries_into_next_period_opening(self):
        self._post_purchase()
        first = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(first, user=self.user)
        start2, end2 = _next_month(self.month_end)
        second = create_vat_return(self.company, start2, end2, user=self.user)
        # الرصيد الدائن 140 لم يخرج نقدًا، فدخل افتتاحيًا في الشهر التالي.
        self.assertEqual(second.opening_balance, Decimal("-140.00"))
        self.assertEqual(second.net_payable, Decimal("-140.00"))
        preview = vat_preview(self.company, start2, end2)
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("-140.00"))
        self.assertEqual(Decimal(preview["carry_forward"]), Decimal("140.00"))

    def test_opening_balance_covers_manual_2100_entries(self):
        """رصيد 2100 الافتتاحي (قيد يدوي سابق) يدخل الإقرار ولا يغيب عنه."""
        post_journal(
            company=self.company,
            # آخر يوم قبل بداية الفترة: فترة مفتوحة داخل السنة المالية القائمة.
            entry_date=self.month_start - datetime.timedelta(days=1),
            description="رصيد ضريبة افتتاحي — اختبار",
            lines=[
                {"account": get_or_create_account(self.company, "5990"), "debit": Decimal("200")},
                {"account": get_or_create_account(self.company, "2100"), "credit": Decimal("200")},
            ],
            source_type="opening_adjustment",
            check_filed_vat_period=False,
        )
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.opening_balance, Decimal("200.00"))
        # صافي الإقرار = الافتتاحي + مخرجات − مدخلات = 200 − 0.
        self.assertEqual(vat.net_payable, Decimal("200.00"))
        self.assertTrue(VatReturn.objects.filter(pk=vat.pk).exists())
