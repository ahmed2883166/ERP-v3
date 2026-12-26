"""بنود HR العالية ٣ و٤ — أساس التأمين: الصفر ليس أجرًا، والأجر المؤرخ لا يُستبدل بأجر اليوم.

البند ٣ (قص تأمين): `_clamp_insurance_base` كان يرفع مقطع الصفر إلى الحد
الأدنى، ثم يُقص الأساس المجمَّع مرة ثانية في `calculate_component`. تعيين
١٦ أبريل بأجر ٢٧٠٠ كان يعطي أساسًا ٢٧٠٠ (شهرًا كاملًا) بدل ١٣٥٠.

البند ٤ (أجر تأمين مؤرخ): كان المحرك يمرّر أجر بطاقة الموظف **اليوم**
كـ fallback، فيتجاوز قراءة الأحداث المؤرخة. إعادة احتساب مارس بعد رفع
يوليو كانت تأخذ ١٦٬٧٠٠ بدل ١٠٬٠٠٠.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent, EmployeeServicePeriod, PayrollResult
from hr.services import calculate_payroll_cycle, insurance_base_for_period, record_insurance_event
from django.test import TestCase

from hr.tests import HrTestBase

APRIL_2027 = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))
MARCH_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))
MIN_BASE = Decimal("2700")
MAX_BASE = Decimal("16700")


class InsuranceZeroSegmentTests(HrTestBase):
    """البند ٣ — مقطع الصفر يبقى صفرًا، ولا قص ثانٍ على الأساس المتناسب."""

    def test_a_midmonth_hire_is_not_lifted_to_the_minimum(self):
        employee = self._employee(code="E-3A", basic="2700", insured=True, insurance_wage="2700", hire="2027-04-16")
        base = insurance_base_for_period(employee, *APRIL_2027, min_base=MIN_BASE, max_base=MAX_BASE)
        # ١٥ يومًا بلا تأمين (صفر) + ١٥ يومًا × ٢٧٠٠ ÷ ٣٠ = ١٣٥٠
        self.assertEqual(base, Decimal("1350.0000"))

    def test_a_midmonth_termination_keeps_the_days_worked_only(self):
        employee = self._employee(code="E-3B", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        employee.termination_date = datetime.date(2027, 4, 15)
        employee.save(update_fields=["termination_date"])
        base = insurance_base_for_period(employee, *APRIL_2027, min_base=MIN_BASE, max_base=MAX_BASE)
        # ١٥ يومًا × ١٠٬٠٠٠ ÷ ٣٠ — لا تُرفع الأيام الخارجة عن الخدمة للحد الأدنى
        self.assertEqual(base, Decimal("5000.0000"))

    def test_the_payroll_line_is_not_clamped_a_second_time(self):
        employee = self._employee(code="E-3C", basic="2700", insured=True, insurance_wage="2700", hire="2027-04-16")
        cycle_id = self._cycle(period=("2027-04-01", "2027-04-30"), payment="2027-05-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        line = result.lines.get(code_snapshot="INS-EMP")
        # ١٣٥٠ × ١١٪ = ١٤٨٫٥٠ (القص الثاني كان يعطي ٢٧٠٠ × ١١٪ = ٢٩٧)
        self.assertEqual(line.amount, Decimal("148.50"))
        self.assertEqual(line.calculation_snapshot["insurance_base"], "1350.0000")


class DatedInsuranceWageTests(HrTestBase):
    """البند ٤ — إعادة احتساب شهر قديم تقرأ الأجر الساري وقتها لا أجر اليوم."""

    def test_a_backdated_recalculation_reads_the_dated_wage(self):
        employee = self._employee(code="E-4A", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 7, 1),
            insurance_wage=Decimal("16700"),
        )
        employee.refresh_from_db()
        self.assertEqual(employee.insurance_wage, Decimal("16700.00"))
        base = insurance_base_for_period(employee, *MARCH_2027, min_base=MIN_BASE, max_base=MAX_BASE)
        self.assertEqual(base, Decimal("10000.0000"))

    def test_a_backdated_payroll_cycle_uses_the_wage_in_force_then(self):
        employee = self._employee(code="E-4B", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 7, 1),
            insurance_wage=Decimal("16700"),
        )
        cycle_id = self._cycle(period=("2027-03-01", "2027-03-31"), payment="2027-04-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        line = result.lines.get(code_snapshot="INS-EMP")
        # ١٠٬٠٠٠ × ١١٪ = ١٬١٠٠ — بأجر يوليو كانت ١٦٬٧٠٠ × ١١٪ = ١٬٨٣٧
        self.assertEqual(line.amount, Decimal("1100.00"))
        self.assertEqual(line.calculation_snapshot["insurance_base"], "10000.0000")

    def test_an_employee_without_events_keeps_the_card_wage(self):
        employee = self._employee(code="E-4C", basic="9000", insured=True, insurance_wage="9000", hire="2026-01-01")
        base = insurance_base_for_period(employee, *MARCH_2027, min_base=MIN_BASE, max_base=MAX_BASE)
        self.assertEqual(base, Decimal("9000.0000"))


class FutureInsuranceEventInCycleTests(HrTestBase):
    """البند ١٤ — حدث تأمين مستقبلي داخل دورة لم تحل لا يصفّر الشهر ولا يقلب الملف."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.services import create_fiscal_year

        create_fiscal_year(cls.company, 2028)

    def test_a_future_termination_does_not_zero_the_month(self):
        employee = self._employee(
            code="E-14A", basic="13548.39", insured=True, insurance_wage="13548.39", hire="2026-01-01"
        )
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.TERMINATE,
            event_date=datetime.date(2028, 2, 15),
        )
        cycle_id = self._cycle(period=("2028-02-01", "2028-02-29"), payment="2028-03-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        employee.refresh_from_db()
        # الملف لم يُقلب: الحدث لم يحل بعد (اليوم في الاختبار ٣١ ديسمبر ٢٠٢٧).
        self.assertTrue(employee.is_insured)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        line = result.lines.get(code_snapshot="INS-EMP")
        # شهر كامل × ١١٪ = ١٤٩٠٫٣٢ — الصفر كان يعطي صفرًا.
        self.assertEqual(line.amount, Decimal("1490.32"))


class EosServiceGapTests(HrTestBase):
    """البند ٩ — مكافأة نهاية الخدمة تُحسب على فترات الخدمة، والفجوة ليست خدمة."""

    def _two_periods(self, code="E-9A"):
        employee = self._employee(code=code, basic="3000", insured=False, insurance_wage="0", hire="2016-01-01")
        employee.contract_type = "fixed"
        employee.save(update_fields=["contract_type"])
        EmployeeServicePeriod.objects.create(
            employee=employee,
            start_date=datetime.date(2016, 1, 1),
            end_date=datetime.date(2019, 12, 31),
        )
        EmployeeServicePeriod.objects.create(employee=employee, start_date=datetime.date(2022, 1, 1))
        return employee

    def test_the_gap_between_two_periods_is_not_paid(self):
        from hr.services import end_of_service_amount, service_years_total

        employee = self._two_periods()
        end = datetime.date(2027, 12, 31)
        # ٤ سنوات + ٦ سنوات = ١٠ (لا ١٢ من التعيين إلى اليوم)
        self.assertEqual(service_years_total(employee, end), Decimal("10"))
        amount = end_of_service_amount(employee, end_date=end, reason="termination")
        self.assertEqual(Decimal(str(amount["amount"])), Decimal("30000.00"))


class SaudiArticle80And85Tests(TestCase):
    """البند ١٠ — م80 (فصل تأديبي: لا مكافأة) واستثناءات م85 (استقالة بسبب موثق: كاملة)."""

    @classmethod
    def setUpTestData(cls):
        from hr.tests import make_company

        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR")

    def _saudi_employee(self, code="SA-10"):
        from hr.models import Employee
        from hr.services import assign_default_components

        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar="موظف سعودي",
            branch=self.branch,
            hire_date=datetime.date(2017, 1, 1),
            basic_salary=Decimal("9000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("9000"),
        )
        assign_default_components(employee)
        return employee

    def test_article_80_dismissal_pays_nothing(self):
        from hr.services import end_of_service_amount

        employee = self._saudi_employee()
        result = end_of_service_amount(employee, end_date=datetime.date(2026, 12, 31), reason="dismissal_art80")
        # ١٠ سنوات خدمة كانت تعطي ٩٠٬٠٠٠ (نصف شهر لأول ٥ + شهر للي بعدها).
        self.assertEqual(Decimal(str(result["amount"])), Decimal("0.00"))
        self.assertIn("م80", result["rule"])

    def test_article_85_resignation_keeps_the_full_award(self):
        from hr.services import end_of_service_amount

        employee = self._saudi_employee(code="SA-10B")
        end = datetime.date(2026, 12, 31)
        plain = end_of_service_amount(employee, end_date=end, reason="resignation")
        documented = end_of_service_amount(
            employee, end_date=end, reason="resignation", article_85_basis="employer_breach"
        )
        # ١٠ سنوات: استقالة عادية كاملة أصلًا — نتحقق من فرق واضح عند ٤ سنوات.
        self.assertEqual(Decimal(str(documented["amount"])), Decimal(str(plain["amount"])))

    def test_article_85_exception_beats_the_short_service_reduction(self):
        from hr.models import Employee
        from hr.services import assign_default_components, end_of_service_amount

        employee = Employee.objects.create(
            company=self.company,
            code="SA-10C",
            full_name_ar="موظف سعودي ٢",
            branch=self.branch,
            hire_date=datetime.date(2023, 1, 1),
            basic_salary=Decimal("9000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("9000"),
        )
        assign_default_components(employee)
        end = datetime.date(2026, 12, 31)  # ٤ سنوات: استقالة عادية = ثلث
        plain = end_of_service_amount(employee, end_date=end, reason="resignation")
        documented = end_of_service_amount(
            employee, end_date=end, reason="resignation", article_85_basis="employer_breach"
        )
        self.assertEqual(Decimal(str(documented["amount"])), Decimal("18000.00"))  # 4 × 0.5 × 9000
        self.assertLess(Decimal(str(plain["amount"])), Decimal(str(documented["amount"])))


class LeaveProvisionCapTests(HrTestBase):
    """البند ١٥ — مخصص الإجازات يحترم فلاج القص على السياسة مثل بدل التسوية."""

    def test_the_settlement_cap_limits_the_provision_target(self):
        from decimal import ROUND_HALF_UP

        from hr.services import leave_balance, leave_policy_for, leave_provision_target

        policy = leave_policy_for(self.company)
        policy.carryover_max_days = Decimal("5")
        policy.carryover_start_year = 2026
        policy.cap_applies_to_settlement = True
        policy.save()

        employee = self._employee(code="E-15A", basic="30000", hire="2020-01-01")
        as_of = datetime.date(2027, 3, 1)
        available = Decimal(str(leave_balance(employee, as_of.year)["balances"]["annual"]["remaining"]))
        target = leave_provision_target(employee, as_of)
        expected = (Decimal("30000") / Decimal("30") * available).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(target, expected)
        # بلا القص كان المخصص يساوي الاستحقاق الكامل (أكبر بكثير).
        policy.cap_applies_to_settlement = False
        policy.save()
        self.assertGreater(leave_provision_target(employee, as_of), target)


class DatedInsurancePackTests(TestCase):
    """البند ٥ — أرقام التأمينات سجل مؤرخ، لا أرقام سنة واحدة تُستخدم للأبد."""

    def test_2026_reads_as_a_confirmed_dated_entry(self):
        from hr.tax_packs import insurance_entry_for_date

        entry, status = insurance_entry_for_date("EG", datetime.date(2026, 5, 1))
        self.assertEqual(status, "confirmed")
        self.assertEqual(entry["min_base"], "2700")

    def test_a_date_after_the_last_entry_is_marked_carried_forward(self):
        from hr.tax_packs import insurance_entry_for_date

        entry, status = insurance_entry_for_date("EG", datetime.date(2027, 1, 15))
        self.assertEqual(status, "carried_forward")
        self.assertEqual(entry["valid_from"], "2026-01-01")

    def test_a_new_dated_year_is_the_one_used(self):
        """إصدار تأمينات أحدث يسري على دورات تاريخه — من الحزمة في القاعدة.

        الإصدار الجديد يُضاف صفًّا مؤرَّخًا في حزمة البلد (كما يحدث عند تغيّر
        أرقام التأمينات)، والمحرك يقرأه عبر `insurance_config_for` — نفس مسار
        الاحتساب — لا عبر قاموس في الذاكرة. إعداد يدوي بلا نسخة حزمة محفوظة
        لا يُستبدل، فالتنبيه لا يغيّر أرقام شركة اختارت قواعدها بنفسها.
        """
        from countries.models import CountryPack, PackInsuranceVersion
        from countries.services import insurance_valid_until
        from hr.services import insurance_config_for

        pack = CountryPack.objects.get(version="EG-2026.1")
        row = PackInsuranceVersion.objects.create(
            pack=pack,
            valid_from=datetime.date(2027, 1, 1),
            valid_to=datetime.date(2027, 12, 31),
            confirmed=True,
            source="اختبار — إصدار أحدث",
            min_base=Decimal("3000"),
            max_base=Decimal("18000"),
            employee_rate=Decimal("11"),
            employer_rate=Decimal("18.75"),
        )
        self.addCleanup(lambda: PackInsuranceVersion.objects.filter(pk=row.pk).delete())
        stored = {
            "insurance_version": "2026-01-01",
            "insurance": {"min_base": "2700", "max_base": "16700", "employee_rate": "11", "employer_rate": "18.75"},
        }

        class _EgyptCompany:
            """المحرك يقرأ من الشركة بلدها فقط في هذا المسار."""

            country = "EG"

        config = insurance_config_for(_EgyptCompany(), None, on_date=datetime.date(2027, 3, 1), stored=stored)
        self.assertEqual(config["min_base"], "3000")
        self.assertEqual(config["max_base"], "18000")
        manual = {"insurance": dict(stored["insurance"])}
        self.assertEqual(
            insurance_config_for(_EgyptCompany(), None, on_date=datetime.date(2027, 3, 1), stored=manual)["min_base"],
            "2700",
        )
        self.assertEqual(insurance_valid_until("EG"), datetime.date(2027, 12, 31))

    def test_a_date_before_the_first_entry_is_refused(self):
        from django.core.exceptions import ValidationError

        from hr.tax_packs import insurance_entry_for_date

        with self.assertRaises(ValidationError):
            insurance_entry_for_date("EG", datetime.date(2020, 1, 1))
