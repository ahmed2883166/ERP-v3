"""ب32 (بند ٤٨): سريان قواعد المرتبات لا يعتمد على ترتيب البذر.

قبل الإصلاح: القواعد تُبذر على أقدم سنة مالية موجودة وقت البذر. سنة أقدم
تُنشأ بعدها (استيراد سنوات قديمة) كانت تبقى بلا قواعد سارية، فتُرفض دوراتها.
الإصلاح: إنشاء سنة مالية أقدم يمدّ سريان القواعد المفتوحة إلى تاريخها.
"""

import datetime

from django.test import TestCase

from core.models import FiscalYear
from core.services import create_fiscal_year
from core.services import create_company_with_setup
from hr.models import PayrollRuleSet
from hr.services import seed_default_ruleset


class RulesetEffectiveFromTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة ترتيب البذر")
        self.company.fiscal_year_start_month = 1
        self.company.save(update_fields=["fiscal_year_start_month"])

    def _open_ruleset(self):
        return PayrollRuleSet.objects.get(company=self.company, is_active=True, effective_to__isnull=True)

    def _base_year(self):
        """أقدم سنة مالية أنشأها إعداد الشركة (كانت ٢٠٢٦ ثابتة، وصارت تتبع ساعة التشغيل)."""
        return FiscalYear.objects.filter(company=self.company).order_by("start_date").first().start_date.year

    def test_creating_an_older_fiscal_year_moves_the_ruleset_back(self):
        # سنة الإعداد موجودة، والقواعد تُبذر عليها.
        base = self._base_year()
        self.assertTrue(FiscalYear.objects.filter(company=self.company, name=str(base)).exists())
        ruleset, created = seed_default_ruleset(self.company)
        self.assertTrue(created)
        self.assertEqual(ruleset.effective_from, datetime.date(base, 1, 1))

        # استيراد سنة أقدم: السريان يمتد إليها.
        create_fiscal_year(self.company, base - 6)
        self.assertEqual(self._open_ruleset().effective_from, datetime.date(base - 6, 1, 1))

    def test_a_later_fiscal_year_does_not_move_the_ruleset(self):
        base = self._base_year()
        seed_default_ruleset(self.company)
        create_fiscal_year(self.company, base + 1)
        self.assertEqual(self._open_ruleset().effective_from, datetime.date(base, 1, 1))
