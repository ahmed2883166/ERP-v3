"""TRE-9 (منخفض): فحص ما قبل الإقفال ينبّه على شيكات مفتوحة داخل السنة.

تنبيه لا مانع: الشيك المستحق/تحت التحصيل يظهر في «notices» مع معاينة
الإقفال، ولا يمنع الإقفال.
"""

import datetime

from accounting.closing import pre_close_notices, preview_close
from core.services import create_fiscal_year

from .tests import ChequeTests


class PreCloseChequeNoticeTests(ChequeTests):
    def setUp(self):
        super().setUp()
        # حدود السنة: الشيك المستحق بعد ١٠ أيام قد يقع في السنة التالية،
        # فالسنة المالية تحت الفحص هي سنة الاستحقاق لا سنة اليوم.
        self.due_year = (self.today + datetime.timedelta(days=10)).year
        self.year = create_fiscal_year(self.company, self.due_year)

    def test_open_cheque_due_in_year_is_a_notice_not_a_blocker(self):
        self._received(due_in_days=10, number="CH-NOTICE")
        notices = pre_close_notices(self.company, self.year)
        kinds = [n["kind"] for n in notices]
        self.assertIn("cheques_open", kinds)
        row = next(n for n in notices if n["kind"] == "cheques_open")
        self.assertEqual(row["count"], 1)
        self.assertIn("CH-NOTICE", row["items"][0]["label"])

    def test_preview_exposes_notices_and_still_can_close(self):
        self._received(due_in_days=10, number="CH-NOTICE-2")
        data = preview_close(self.company, self.year)
        self.assertIn("notices", data)
        self.assertTrue(any(n["kind"] == "cheques_open" for n in data["notices"]))
        # لا مانع من الشيك نفسه: قائمة الموانع لا تحمل cheques_open.
        self.assertFalse(any(b["kind"] == "cheques_open" for b in data["blockers"]))

    def test_no_notice_when_no_open_cheques(self):
        self.assertEqual(pre_close_notices(self.company, self.year), [])
