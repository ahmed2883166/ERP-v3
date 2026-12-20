"""بند M-049 (مراجعة 18/12) — حدود تأمين سنة معينة تُبذر مفتوحة النهاية.

مجموعة القواعد الافتراضية تُنشأ بـ`effective_to = None`، فحدود أجر الاشتراك
(الحد الأدنى والأقصى) تظل سارية بعد انتهاء سنتها بلا أي تنبيه، والحدان
يتغيّران سنويًا. التنبيه الحالي يقارن أرقام الشركة بأرقام الحزمة في الكود،
فيسكت تمامًا حين لا تتغيّر الحزمة — وهو الغالب: الحزمة تحمل سنة واحدة.

الآن التنبيه يكشف أيضًا انقضاء سنة الإصدار: قواعد إصدار ٢٠٢٦ تُطبَّق في
٢٠٢٧ تنبيه صريح بأن الحدود تحتاج مراجعة السنة الجديدة.
"""

import datetime

from django.test import override_settings

from hr.services import insurance_pack_status
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class PreviousYearPackTests(HrTestBase):
    def test_ruleset_from_a_previous_year_is_flagged(self):
        status = insurance_pack_status(self.company)
        self.assertTrue(status["checked"])
        self.assertTrue(status["year_drift"])
        # الحزمة منتهية كذلك، فالتنبيه الظاهر هو تنبيه الانتهاء لا تنبيه السنة.
        self.assertFalse(status["stale"])
        self.assertIn("2027", status["expiry_message"])
        self.assertIn("2026", status["expiry_message"])


@override_settings(TEST_TODAY=datetime.date(2026, 6, 1))
class SameYearPackTests(HrTestBase):
    def test_ruleset_from_the_current_year_is_not_flagged(self):
        status = insurance_pack_status(self.company)
        self.assertTrue(status["checked"])
        self.assertFalse(status["stale"])
        self.assertFalse(status["year_drift"])
        self.assertEqual(status["message"], "")
