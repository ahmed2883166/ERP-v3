"""M-051: حدث التأمين في منتصف الشهر يُطبَّق باليوم لا بالشهر.

قبل: `insurance_base` كان أجرًا واحدًا للدورة كلها، فحدث في 16 من الشهر
إما يُطبَّق على الشهر كله أو لا يُطبَّق خالص. الآن الفترة تتقسم عند
تاريخ الحدث، وكل جزء يُنسب بأيامه التقويمية (لا أيام العمل: الاشتراك
شهري)، ومجموع الجزأين = نفس أجر الشهر المكافئ.

اختبارات الوحدة على `insurance_base_for_period` (حساب صرف)، واختبار
تكامل واحد على سطر INS-EMP في دورة مرتبات حقيقية.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent
from hr.services import (
    _insurance_rates,
    insurance_base_for_period,
    insurance_base_segments,
    record_insurance_event,
)
from hr.tests import HrTestBase

APRIL_2027 = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))  # 30 يومًا


class InsuranceMidMonthBaseTests(HrTestBase):
    def _insured(self, code="E-M051", wage="10000", hire="2026-01-01"):
        return self._employee(code=code, basic=wage, insured=True, insurance_wage=wage, hire=hire)

    def test_a_midmonth_wage_change_is_weighted_by_calendar_days(self):
        employee = self._insured()
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 16),
            insurance_wage_snapshot=Decimal("12000"),
        )
        base = insurance_base_for_period(employee, *APRIL_2027)
        # 15 يومًا × 10,000 + 15 يومًا × 12,000 ÷ 30 = 11,000
        self.assertEqual(base, Decimal("11000.0000"))
        segments = insurance_base_segments(employee, *APRIL_2027)
        self.assertEqual(
            segments,
            [
                (datetime.date(2027, 4, 1), datetime.date(2027, 4, 15), Decimal("10000")),
                (datetime.date(2027, 4, 16), datetime.date(2027, 4, 30), Decimal("12000")),
            ],
        )

    def test_the_two_parts_add_up_to_the_full_month(self):
        employee = self._insured()
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 16),
            insurance_wage_snapshot=Decimal("12000"),
        )
        whole = insurance_base_for_period(employee, *APRIL_2027)
        first = insurance_base_for_period(employee, datetime.date(2027, 4, 1), datetime.date(2027, 4, 15))
        second = insurance_base_for_period(employee, datetime.date(2027, 4, 16), datetime.date(2027, 4, 30))
        self.assertEqual((first * 15 + second * 15) / 30, whole)
        # والجزء الأول بالقديم والثاني بالجديد — لا الشهر كله بواحد منهما.
        self.assertEqual(first, Decimal("10000.0000"))
        self.assertEqual(second, Decimal("12000.0000"))

    def test_a_midmonth_hire_pays_only_the_days_after_it(self):
        employee = self._insured(code="E-M051-H", hire="2027-04-16")
        base = insurance_base_for_period(employee, *APRIL_2027)
        self.assertEqual(base, Decimal("5000.0000"))  # 15 يومًا من 30

    def test_a_midmonth_termination_stops_at_the_last_day(self):
        employee = self._insured(code="E-M051-T")
        employee.termination_date = datetime.date(2027, 4, 15)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=("termination_date", "employment_status"))
        base = insurance_base_for_period(employee, *APRIL_2027)
        self.assertEqual(base, Decimal("5000.0000"))

    def test_a_suspension_zeroes_the_rest_of_the_month(self):
        employee = self._insured(code="E-M051-S")
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.SUSPEND,
            event_date=datetime.date(2027, 4, 21),
            insurance_wage_snapshot=Decimal("0"),
        )
        base = insurance_base_for_period(employee, *APRIL_2027)
        self.assertEqual(base, Decimal("6666.6667"))  # 20 يومًا من 30

    def test_an_uninsured_employee_has_no_base(self):
        employee = self._employee(code="E-M051-U", basic="9000", insured=False, insurance_wage="0", hire="2026-01-01")
        self.assertEqual(insurance_base_for_period(employee, *APRIL_2027), Decimal("0"))


class InsuranceMidMonthPayrollTests(HrTestBase):
    def _insured(self, code="E-M051", wage="10000", hire="2026-01-01"):
        return self._employee(code=code, basic=wage, insured=True, insurance_wage=wage, hire=hire)

    def test_the_payroll_insurance_line_uses_the_split(self):
        employee = self._employee(
            code="E-M051-P", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01"
        )
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 16),
            insurance_wage=Decimal("12000"),
        )
        cycle_id = self._cycle(period=APRIL_2027, payment="2027-05-05")
        self._run_cycle_to(cycle_id, "calculated")

        from hr.models import PayrollCycle

        cycle = PayrollCycle.objects.get(pk=cycle_id)
        result = cycle.results.get(employee=employee)
        employee_rate, _employer_rate, _min_base, _max_base = _insurance_rates(cycle, employee)
        expected = (Decimal("11000") * employee_rate / Decimal("100")).quantize(Decimal("0.01"))
        line = result.lines.get(code_snapshot="INS-EMP")
        self.assertEqual(line.amount, expected)
        # ولو كان الشهر كله بالأجر القديم لكان أقل — الفرق مش صفر.
        old_month = (Decimal("10000") * employee_rate / Decimal("100")).quantize(Decimal("0.01"))
        self.assertNotEqual(line.amount, old_month)

    def test_a_hire_with_a_subscription_event_the_same_day(self):
        """التعيين والاشتراك في نفس اليوم: الأيام قبله صفر لا بالأجر الحالي."""
        employee = self._insured(code="E-M051-HS", hire="2027-04-16")
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=datetime.date(2027, 4, 16),
            insurance_wage_snapshot=Decimal("10000"),
            previous_wage_snapshot=Decimal("0"),
        )
        self.assertEqual(insurance_base_for_period(employee, *APRIL_2027), Decimal("5000.0000"))

    def test_a_hire_with_a_wage_change_after_it(self):
        """تعيين 16 وتعديل أجر 21: 5 أيام بالقديم + 10 بالجديد، وقبل التعيين صفر."""
        employee = self._insured(code="E-M051-HW", hire="2027-04-16")
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 21),
            insurance_wage_snapshot=Decimal("12000"),
            previous_wage_snapshot=Decimal("10000"),
        )
        self.assertEqual(insurance_base_for_period(employee, *APRIL_2027), Decimal("5666.6667"))


class InsuranceEventBackfillTests(HrTestBase):
    def test_the_backfill_fills_every_event_but_the_first(self):
        import importlib

        from django.apps import apps as django_apps

        employee = self._employee(code="E-BF", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        for day, wage in ((16, "10000"), (21, "12000"), (26, "13000")):
            EmployeeInsuranceEvent.objects.create(
                employee=employee,
                action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
                event_date=datetime.date(2027, 4, day),
                insurance_wage_snapshot=Decimal(wage),
            )
        # نحاكي صفوفًا قديمة: اللقطة السابقة فاضية عند الجميع.
        EmployeeInsuranceEvent.objects.filter(employee=employee).update(previous_wage_snapshot=None)
        migration = importlib.import_module("hr.migrations.0031_insurance_event_previous_wage_backfill")
        migration.backfill_previous_wages(django_apps, None)
        events = list(EmployeeInsuranceEvent.objects.filter(employee=employee).order_by("event_date", "id"))
        self.assertIsNone(events[0].previous_wage_snapshot)
        self.assertEqual(events[1].previous_wage_snapshot, Decimal("10000.0000"))
        self.assertEqual(events[2].previous_wage_snapshot, Decimal("12000.0000"))
        # وبعد الباكفيل التقسيم بقى شغال على الصفوف التاريخية.
        self.assertEqual(
            insurance_base_for_period(employee, *APRIL_2027),
            Decimal("10833.3333"),
        )

    def test_the_backfill_never_overwrites_an_existing_snapshot(self):
        """صف لقطته صح بعد 0029 يفضل زي ما هو — الباكفيل بيكتب على الفاضي بس."""
        import importlib

        from django.apps import apps as django_apps

        employee = self._employee(code="E-BF2", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 16),
            insurance_wage_snapshot=Decimal("12000"),
            previous_wage_snapshot=Decimal("10000"),
        )
        kept = EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, 21),
            insurance_wage_snapshot=Decimal("13000"),
            # الأجر الفعلي تغيّر بين الحدثين بلا حدث تأميني — لقطة الموظف
            # الحقيقية 11,000 مش لقطة الحدث السابق 12,000.
            previous_wage_snapshot=Decimal("11000"),
        )
        migration = importlib.import_module("hr.migrations.0031_insurance_event_previous_wage_backfill")
        migration.backfill_previous_wages(django_apps, None)
        kept.refresh_from_db()
        self.assertEqual(kept.previous_wage_snapshot, Decimal("11000.0000"))
