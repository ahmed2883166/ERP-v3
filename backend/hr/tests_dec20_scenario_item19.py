"""سيناريو بند ١٩ (مش متأكد): مؤمَّن بأجر تأميني صفر — معاينة مقابل فعلي.

السؤال: هل قسط المعاينة (المفروض ٢٩٧ / ٥٠٦٫٢٥ على الحد الأدنى) يختلف عن
القسط الفعلي في دورة محسوبة؟ المعاينة تستدعي نفس محرك الاحتساب داخل
معاملة تُلغى، فالمفروض يتطابقا — والتست يثبت ده بالأرقام.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee, PayrollCycle, PayrollRuleSet
from hr.services import (
    assign_default_components,
    calculate_payroll_cycle,
    preview_payroll_cycle,
    seed_company_hr_defaults,
)

D = Decimal


class Item19ScenarioTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_company_hr_defaults(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2027)
        self.ruleset = PayrollRuleSet.objects.get(company=self.company)
        self.employee = Employee.objects.create(
            company=self.company,
            code="Z0",
            full_name_ar="مؤمَّن بأجر صفر",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=D("10000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=D("0"),
        )
        assign_default_components(self.employee)
        self.cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            payment_date=datetime.date(2027, 2, 5),
            rule_set=self.ruleset,
        )

    def test_preview_matches_actual_for_zero_insured_wage(self):
        preview = preview_payroll_cycle(self.cycle.pk)
        preview_lines = {
            line["code"]: D(line["amount"])
            for line in preview["employees"][0]["lines"]
            if line["code"].startswith("INS")
        }
        calculate_payroll_cycle(self.cycle.pk)
        actual_lines = {
            line.code_snapshot: line.amount
            for line in self.cycle.results.get().lines.all()
            if line.code_snapshot.startswith("INS")
        }
        print("preview", preview_lines, "actual", actual_lines)
        self.assertEqual(preview_lines, actual_lines)
        # الحد الأدنى مطبَّق: القسط ليس صفرًا.
        self.assertEqual(actual_lines["INS-EMP"], D("297.0000"))
        self.assertEqual(actual_lines["INS-EMPR"], D("506.2500"))
