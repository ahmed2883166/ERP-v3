"""بذر نسب التأمينات: شركة بلا قواعد تأخذ حزمة بلدها بنسبها.

قرار ١٩ ديسمبر ٢٠٢٦: مسير المرتبات كان يخرج بصافي = الإجمالي بلا أي
استقطاع حين لا تحمل مجموعة قواعد الشركة نسب تأمينات. البذر يضع حزمة
البلد (مصر ١١٪ / ١٨٫٧٥٪ بحد أدنى ٢٧٠٠ وأقصى ١٦٧٠٠)، ومجموعة قواعد
موجودة لا تُستبدل لأن أرقامها اختيار صاحبها.
"""

from decimal import Decimal

from django.test import TestCase

from core.services import create_company_with_setup
from hr.models import PayrollRuleSet
from hr.services import seed_default_ruleset


class DefaultInsuranceRulesetTests(TestCase):
    def test_egypt_company_gets_insurance_rates(self):
        company = create_company_with_setup(name="شركة تأمينات مصر", country="EG")
        ruleset, created = seed_default_ruleset(company)
        self.assertTrue(created)
        self.assertTrue(ruleset.is_active)
        insurance = ruleset.configuration["insurance"]
        self.assertEqual(Decimal(insurance["employee_rate"]), Decimal("11"))
        self.assertEqual(Decimal(insurance["employer_rate"]), Decimal("18.75"))
        self.assertEqual(Decimal(insurance["min_base"]), Decimal("2700"))
        self.assertEqual(Decimal(insurance["max_base"]), Decimal("16700"))
        self.assertEqual(ruleset.configuration["insurance_version"], "2026-01-01")

    def test_saudi_company_gets_its_own_rates(self):
        company = create_company_with_setup(name="شركة تأمينات السعودية", country="SA")
        ruleset, _created = seed_default_ruleset(company)
        insurance = ruleset.configuration["insurance"]
        self.assertEqual(Decimal(insurance["min_base"]), Decimal("1500"))
        self.assertEqual(Decimal(insurance["max_base"]), Decimal("45000"))

    def test_existing_ruleset_is_not_replaced(self):
        company = create_company_with_setup(name="شركة لها قواعد")
        first, _created = seed_default_ruleset(company)
        second, created_again = seed_default_ruleset(company)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(PayrollRuleSet.objects.filter(company=company, is_active=True).count(), 1)
