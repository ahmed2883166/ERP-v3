"""بند LM-002 (مراجعة 18/12) — ترتيب إسنادات البنود غير محدد.

استعلام إسنادات البنود كان بلا ترتيب صريح، والـMeta ترتّب بتاريخ السريان
وحده. بندان بنفس تاريخ السريان كان ترتيبهما يتبع خطة الاستعلام (ترتيب
الإدخال عمليًا)، وترتيب السطور يحدد أي بند «أساسه الإجمالي» يرى ما قبله —
فالرقم يتغيّر بين تشغيلين لنفس الدورة.

الآن الترتيب بكود البند ثم رقمه ثم رقم الإسناد: ثابت ومتوقّع في الشاشة
وفي الاحتساب.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")
EFFECTIVE = datetime.date(2027, 1, 1)


class ComponentOrderTests(HrTestBase):
    def _component(self, code, amount):
        component = PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=f"بند {code}",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=component,
            value=Decimal(amount),
            effective_from=EFFECTIVE,
        )
        return component

    def test_lines_follow_the_component_code_not_the_insertion_order(self):
        self.employee = self._employee(code="E971", basic="10000", insured=False, insurance_wage="0")
        # يُدخل «ZZZ» أولًا و«AAA» بعده: الترتيب الصحيح كودًا يخالف الإدخال.
        self._component("ZZZ_LATE", "2000")
        self._component("AAA_EARLY", "1000")
        cycle = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle, actor=self.user)
        result = PayrollResult.objects.get(cycle=cycle, employee=self.employee)
        codes = [line.code_snapshot for line in result.lines.all()]
        self.assertIn("AAA_EARLY", codes)
        self.assertIn("ZZZ_LATE", codes)
        self.assertLess(codes.index("AAA_EARLY"), codes.index("ZZZ_LATE"))

    def test_gross_based_component_sees_a_stable_prefix(self):
        # بند أساسه «الإجمالي» يقرأ ما حُسب قبله فقط: بترتيب الكود يرى
        # «AAA_EARLY» وحده، لا «ZZZ_LATE» الذي يأتي بعده.
        self.employee = self._employee(code="E972", basic="10000", insured=False, insurance_wage="0")
        self._component("AAA_EARLY", "1000")
        self._component("ZZZ_LATE", "2000")
        gross_component = PayrollComponent.objects.create(
            company=self.company,
            code="MMM_GROSS",
            name_ar="نسبة من الإجمالي",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            base="gross",
            default_value=Decimal("0"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=gross_component,
            value=Decimal("10"),
            effective_from=EFFECTIVE,
        )
        cycle = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle, actor=self.user)
        result = PayrollResult.objects.get(cycle=cycle, employee=self.employee)
        amounts = {line.code_snapshot: line.amount for line in result.lines.all()}
        basic = Decimal("10000.00")
        self.assertEqual(amounts["MMM_GROSS"], (basic + Decimal("1000.00")) * Decimal("10") / Decimal("100"))
