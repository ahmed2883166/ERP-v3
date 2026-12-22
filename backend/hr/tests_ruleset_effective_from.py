"""بند 37 — مجموعة قواعد المرتبات تُبذر بسريان أقدم سنة مالية لا أحدثها.

البذر من أحدث سنة كان يرفض دورات السنوات الأقدم («المجموعة المختارة لا
تغطي كامل فترة الدورة»)، فيتوقف أي ترحيل تاريخي عند أول دورة مرتبات.
"""

import datetime

from django.test import TestCase

from core.models import FiscalYear
from core.services import create_company_with_setup
from hr.services import seed_default_ruleset


class DefaultRulesetEffectiveFromTests(TestCase):
    def test_ruleset_starts_at_the_oldest_fiscal_year(self):
        company = create_company_with_setup(name="شركة بذر القواعد")
        FiscalYear.objects.create(
            company=company,
            name="2020",
            start_date=datetime.date(2020, 1, 1),
            end_date=datetime.date(2020, 12, 31),
        )
        ruleset, created = seed_default_ruleset(company)
        self.assertTrue(created)
        self.assertEqual(ruleset.effective_from, datetime.date(2020, 1, 1))
        self.assertIsNone(ruleset.effective_to)
