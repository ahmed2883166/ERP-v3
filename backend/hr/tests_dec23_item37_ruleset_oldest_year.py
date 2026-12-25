"""بند ٣٧ — مجموعة قواعد المرتبات تُبذر بسريان أقدم سنة مالية لا أحدثها.

البذر كان يأخذ `order_by("-start_date")` (أحدث سنة)، فتُرفض دورات المرتبات
في السنوات الأقدم لأن القواعد تبدأ بعدها.
"""

import datetime

from django.test import TestCase

from core.models import FiscalYear
from core.services import create_company_with_setup
from hr.services import seed_default_ruleset
from modules.services import activate_core_modules


class RulesetOldestFiscalYearTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة قواعد")
        activate_core_modules(cls.company)

    def test_ruleset_starts_at_the_oldest_fiscal_year(self):
        oldest = FiscalYear.objects.filter(company=self.company).order_by("start_date").first()
        self.assertIsNotNone(oldest, "الشركة الجديدة بلا سنة مالية")
        # سنة أحدث من الأقدم: البذر لازم يختار الأقدم رغم وجودها.
        FiscalYear.objects.create(
            company=self.company,
            name="سنة أحدث",
            start_date=oldest.start_date + datetime.timedelta(days=800),
            end_date=oldest.start_date + datetime.timedelta(days=1160),
            is_closed=True,
        )
        ruleset, created = seed_default_ruleset(self.company)
        self.assertTrue(created)
        self.assertEqual(
            ruleset.effective_from,
            oldest.start_date,
            "مجموعة القواعد لازم تسري من أقدم سنة مالية، لا أحدثها",
        )
