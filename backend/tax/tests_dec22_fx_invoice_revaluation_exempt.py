"""إعادة تقييم فواتير العملة الأجنبية داخل فترة إقرار مقدَّم — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية عالي #٣: قيود إعادة تقييم الفواتير المفتوحة تُرحَّل
بمصدر `fx_invoice_revaluation`، وكانت غير موجودة في
`FILED_PERIOD_EXEMPT_SOURCES` بينما `fx_revaluation` موجودة. فترحيل فروق
العملة غير المحققة عن شهر سبق تقديم إقراره كان يُرفض بـ«لا يمكن الترحيل
داخل فترة إقرار مقدَّم» رغم أن القيد لا يمسّ 2100 ولا أي رقم في الإقرار.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import post_journal
from tax.services import create_vat_return, submit_vat_return
from tax.tests import make_company

NOV_START = datetime.date(2026, 11, 1)
NOV_END = datetime.date(2026, 11, 30)


class FxInvoiceRevaluationFiledPeriodTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # فترة مقدَّمة فعلًا: إقرار نوفمبر ٢٠٢٦.
        vat = create_vat_return(self.company, NOV_START, NOV_END, user=self.user)
        submit_vat_return(vat, user=self.user)

    def _post(self, entry_date, source_type):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="إعادة تقييم فرق عملة",
            lines=[
                {"account": "1100", "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": "4720", "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type=source_type,
            created_by=self.user,
        )

    def test_invoice_revaluation_is_allowed_inside_filed_period(self):
        entry = self._post(datetime.date(2026, 11, 20), "fx_invoice_revaluation")
        self.assertEqual(entry.source_type, "fx_invoice_revaluation")

    def test_other_sources_are_still_blocked_inside_filed_period(self):
        with self.assertRaises(ValidationError):
            self._post(datetime.date(2026, 11, 20), "manual")
