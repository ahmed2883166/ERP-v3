"""كشف الإضافي وكشف الجمع: صف لكل موظف، ولا احتساب مرتين.

سيناريو التكرار: تطبيقان لنفس البند في الشهر نفسه (تطبيق أُعيد أو مستند
مكرر) — الكشف يعرض الموظف مرة واحدة وإجماليه لا يتضاعف، لأن المصدر لقطة
صفوف المستند الأحدث لا جمع كل اللقطات.

كذلك: العمود المتغيّر بين الكشفين مدخل البند — نسبة الإضافة للإضافي،
وعدد الأيام للجمع — والصفوف مرتّبة بالأقدمية (تاريخ التعيين).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_company_with_setup
from hr.models import ComponentApplication, Employee, PayrollComponent
from reports.services import separate_sheet_report


class SeparateSheetDuplicationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة كشوف منفصلة")
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.overtime = PayrollComponent.objects.create(
            company=cls.company,
            code="OVT-SHEET",
            name_ar="الإضافي",
            kind="earning",
            method="percent_basic",
            default_value=Decimal("50"),
            payout_mode="separate",
            is_active=True,
        )
        cls.allowance = PayrollComponent.objects.create(
            company=cls.company,
            code="DAYS-SHEET",
            name_ar="الجمع",
            kind="earning",
            method="days",
            default_value=Decimal("1"),
            payout_mode="separate",
            is_active=True,
        )
        cls.senior = cls._employee("E-1", "الموظف الأقدم", datetime.date(2020, 1, 1))
        cls.junior = cls._employee("E-2", "الموظف الأحدث", datetime.date(2024, 6, 1))

    @classmethod
    def _employee(cls, code, name, hire_date):
        return Employee.objects.create(
            company=cls.company,
            code=code,
            full_name_ar=name,
            branch=cls.branch,
            hire_date=hire_date,
            basic_salary=Decimal("10000"),
            currency=cls.company.currency,
        )

    def _application(self, component, rows, year=2026, month=12):
        return ComponentApplication.objects.create(
            company=self.company,
            component=component,
            year=year,
            month=month,
            mode=ComponentApplication.Mode.ONCE,
            scope=ComponentApplication.Scope.LIST,
            effective_from=datetime.date(year, month, 1),
            payout_mode="separate",
            applied_count=len(rows),
            total_amount=sum(Decimal(row["amount"]) for row in rows),
            net_amount=sum(Decimal(row["amount"]) for row in rows),
            rows=rows,
        )

    def _row(self, employee, amount, input_value):
        return {
            "employee": employee.pk,
            "code": employee.code,
            "name": employee.full_name_ar,
            "basic_salary": str(employee.basic_salary),
            "input_value": input_value,
            "amount": amount,
        }

    def test_two_applications_same_month_count_once(self):
        """سيناريو التكرار: تطبيقان لنفس البند في الشهر — صف واحد لا صفّان."""
        self._application(self.overtime, [self._row(self.senior, "5000.00", "50")])
        self._application(self.overtime, [self._row(self.senior, "5000.00", "50")])
        report = separate_sheet_report(
            self.company,
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 31),
            kind="overtime",
        )
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(report["rows"][0]["amount"], "5000.00")
        self.assertEqual(report["totals"]["amount"], "5000.00")

    def test_overtime_sheet_shows_percentage_column_and_orders_by_seniority(self):
        self._application(
            self.overtime,
            [
                self._row(self.junior, "2000.00", "20"),
                self._row(self.senior, "5000.00", "50"),
            ],
        )
        report = separate_sheet_report(
            self.company,
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 31),
            kind="overtime",
        )
        self.assertEqual(report["input_label"], "نسبة الإضافة")
        self.assertEqual([row["employee_name"] for row in report["rows"]], ["الموظف الأقدم", "الموظف الأحدث"])
        self.assertEqual([row["input_value"] for row in report["rows"]], ["50", "20"])
        self.assertEqual([row["serial"] for row in report["rows"]], [1, 2])
        self.assertEqual(report["totals"]["amount"], "7000.00")

    def test_allowance_sheet_shows_days_column(self):
        self._application(self.allowance, [self._row(self.senior, "3000.00", "15")])
        report = separate_sheet_report(
            self.company,
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 31),
            kind="allowance",
        )
        self.assertEqual(report["input_label"], "عدد الأيام")
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(report["rows"][0]["input_value"], "15")

    def test_other_months_are_outside_the_period(self):
        self._application(self.overtime, [self._row(self.senior, "5000.00", "50")], month=11)
        report = separate_sheet_report(
            self.company,
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 31),
            kind="overtime",
        )
        self.assertEqual(report["rows"], [])
        self.assertEqual(report["totals"]["amount"], "0.00")
