"""بندا ١٧ و١٨ من تقرير الضرائب: تقريرا ضريبة كسب العمل والتأمينات.

١٧ — دورة معتمدة غير مرحّلة كانت تُعرض كأنها التزام قائم بلا قيد في
2110/2210، فلا يُعرف من التقرير ما رُحّل فعلًا ولا يطابق الدفاتر.
الحل: وسم «مرحّل/غير مرحّل» على كل صف، ومجاميع منفصلة، ومطابقة المرحّل
بحركة الحساب الدفترية.

١٨ — الضريبة كانت تعدّ ضريبة الشرائح وحدها فتُسقط ضريبة المكافأة (فرق
سنوي)، والتأمينات كانت تُسقط سطر تأمينات الإجازة بدون راتب المحمَّلة
على الموظف (INS-RECV) فيقل الإجمالي عن التزام 2210.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.models import Employee, PayrollCycle, PayrollResult, PayrollResultLine, PayrollRuleSet
from hr.services import seed_company_hr_defaults
from reports.services import payroll_tax, social_insurance
from reports.tests_tax import JAN_2027, make_tax_company

D = Decimal


class TaxReportsOpenItemsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_tax_company()
        seed_company_hr_defaults(self.company)
        self.ruleset = PayrollRuleSet.objects.get(company=self.company)
        self.employee = Employee.objects.create(
            company=self.company,
            code="E100",
            full_name_ar="موظف ١٠٠",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=D("50000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=D("16700"),
        )

    def _cycle(self, status=PayrollCycle.Status.APPROVED):
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=JAN_2027[0],
            period_end=JAN_2027[1],
            payment_date=datetime.date(2027, 2, 5),
            rule_set=self.ruleset,
        )
        # الحالة تُضبط بعد إنشاء النتيجة: حارس السطور يمنع الكتابة على دورة
        # مرحّلة، فنبنيها «محسوبة» ثم نرفع حالتها كما يفعل مسار الترحيل.
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=self.employee,
            branch=self.branch,
            basic_salary_snapshot=D("50000"),
            earnings_total=D("51837"),
            employee_deductions_total=D("12266.17"),
            employer_share_total=D("3131.25"),
            net_pay=D("39570.83"),
            company_cost=D("54968.25"),
        )
        lines = [
            ("SAL-BASIC", "الأساسي", "earning", D("51837"), False, {}),
            (
                "TAX",
                "ضريبة كسب العمل",
                "deduction",
                D("9979.17"),
                False,
                {"method": "progressive_tax", "taxable_base": "50000"},
            ),
            (
                "TAX-BONUS",
                "ضريبة المكافأة — فرق سنوي",
                "deduction",
                D("250.00"),
                False,
                {"method": "bonus_marginal_tax", "bonus_taxable": "3000"},
            ),
            (
                "INS-EMP",
                "تأمينات الموظف",
                "deduction",
                D("1837.00"),
                False,
                {"method": "employee_insurance", "declared_insurance_wage": "16700"},
            ),
            (
                "INS-EMPR",
                "تأمينات صاحب العمل",
                "employer_share",
                D("3131.25"),
                False,
                {"method": "employer_insurance", "declared_insurance_wage": "16700"},
            ),
            (
                "INS-RECV",
                "تأمينات يتحملها الموظف (مديونية)",
                "employer_share",
                D("300.00"),
                False,
                {"unpaid_leave": True, "employee_share": "1837.00", "employer_share": "3431.25"},
            ),
        ]
        for code, name, kind, amount, display_only, snapshot in lines:
            PayrollResultLine.objects.create(
                result=result,
                code_snapshot=code,
                name_snapshot=name,
                kind_snapshot=kind,
                amount=amount,
                display_only=display_only,
                calculation_snapshot=snapshot,
            )
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=status)
        return PayrollCycle.objects.get(pk=cycle.pk)

    def test_bonus_tax_is_counted_in_payroll_tax(self):
        self._cycle()
        result = payroll_tax(self.company, *JAN_2027)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        # 9979.17 شرائح + 250.00 مكافأة — إسقاط المكافأة كان يخفض الإقرار.
        self.assertEqual(D(row["bonus_tax"]), D("250.00"))
        self.assertEqual(D(row["tax"]), D("10229.17"))
        self.assertEqual(D(result["totals"]["tax"]), D("10229.17"))

    def test_unpaid_leave_insurance_appears_in_social_insurance(self):
        self._cycle()
        result = social_insurance(self.company, *JAN_2027)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(D(row["employee_share"]), D("1837.00"))
        self.assertEqual(D(row["employer_share"]), D("3131.25"))
        # مديونية الموظف سطر مستقل، لا حصة على الشركة ولا تُسقط.
        self.assertEqual(D(row["insurance_receivable"]), D("300.00"))
        # الإجمالي (حصة الموظف + صاحب العمل) لا يضم مديونية الموظف، لأنها
        # ليست مصروفًا على الشركة؛ «إجمالي الالتزام» يضمها لأنه ما يطابق 2210
        # (دائن الحصة الكاملة + دائن مديونية الموظف).
        self.assertEqual(D(result["totals"]["total"]), D("4968.25"))
        self.assertEqual(D(result["totals"]["total_liability"]), D("5268.25"))

    def test_approved_cycle_is_flagged_unposted_and_kept_out_of_posted_totals(self):
        self._cycle(status=PayrollCycle.Status.APPROVED)
        result = payroll_tax(self.company, *JAN_2027)
        self.assertFalse(result["rows"][0]["posted"])
        self.assertEqual(result["rows"][0]["cycle_status"], PayrollCycle.Status.APPROVED)
        self.assertEqual(D(result["totals"]["tax_posted"]), D("0.00"))
        self.assertEqual(D(result["totals"]["tax_unposted"]), D("10229.17"))
        # لا قيد مرحّل بعد ⇒ الحركة الدفترية صفر والمطابقة تُظهر الفارق نفسه.
        self.assertEqual(D(result["totals"]["ledger_tax"]), D("0.00"))
        self.assertEqual(D(result["totals"]["ledger_tax_difference"]), D("0.00"))

        PayrollCycle.objects.filter(company=self.company).update(status=PayrollCycle.Status.POSTED)
        result = payroll_tax(self.company, *JAN_2027)
        self.assertTrue(result["rows"][0]["posted"])
        self.assertEqual(D(result["totals"]["tax_posted"]), D("10229.17"))
        self.assertEqual(D(result["totals"]["tax_unposted"]), D("0.00"))
        # دورة مرحّلة بلا قيد فعلي (لا ترحيل في هذا الاختبار): المطابقة تكشفها.
        self.assertEqual(D(result["totals"]["ledger_tax_difference"]), D("10229.17"))

    def test_social_insurance_separates_posted_from_unposted(self):
        self._cycle(status=PayrollCycle.Status.APPROVED)
        result = social_insurance(self.company, *JAN_2027)
        self.assertEqual(D(result["totals"]["posted_liability"]), D("0.00"))
        self.assertEqual(D(result["totals"]["unposted_liability"]), D("5268.25"))
        self.assertEqual(D(result["totals"]["ledger_insurance"]), D("0.00"))
