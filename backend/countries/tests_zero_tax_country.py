"""دولة بلا ضرائب ولا تأمينات (صفر/صفر): صافي المرتب بلا أي خصم.

السؤال الذي يجيب عنه هذا الملف: هل يرجع المحرك لأرقام مصر (نسب التأمينات
أو شرائح ضريبة الدخل) حين تكون أرقام بلد الشركة صفرًا أو غير معرَّفة؟

الجواب المطلوب إثباته: لا. الأرقام تأتي من حزمة البلد وحدها، والصفر يبقى
صفرًا، وغياب جدول ضريبة = لا ضريبة دخل. الدولة هنا افتراضية (كود QT) لأن
قواعد بلد حقيقي لا تُخمَّن في تست.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from countries.models import Country, CountryPack, PackChartAccount, PackInsuranceVersion
from countries.services import has_income_tax, pack_insurance_config
from accounting.services import DEFAULT_CHART
from accounting.statement_class import derive_statement_class
from hr.models import Employee, PayrollCycle, PayrollResult, PayrollRuleSet
from hr.services import assign_default_components, calculate_payroll_cycle, insurance_config_for
from hr.tests import make_company

ZERO = "QT"


def build_zero_country():
    country, _ = Country.objects.get_or_create(
        code=ZERO,
        defaults={"name_ar": "دولة بلا ضرائب (اختبار)", "name_en": "Zeroland", "is_active": True, "sort_order": 901},
    )
    country.is_active = True
    country.save(update_fields=["is_active"])
    pack = CountryPack.objects.create(
        country=country,
        version="QT-2026.1",
        effective_from=datetime.date(2026, 1, 1),
        status=CountryPack.Status.ACTIVE,
        source_note="حزمة اختبار — دولة بلا ضرائب ولا تأمينات",
    )
    PackInsuranceVersion.objects.create(
        pack=pack,
        valid_from=datetime.date(2026, 1, 1),
        valid_to=None,
        confirmed=True,
        source="اختبار",
        min_base=Decimal("0"),
        max_base=Decimal("0"),
        employee_rate=Decimal("0"),
        employer_rate=Decimal("0"),
    )
    for position, (code, name, kind) in enumerate(DEFAULT_CHART):
        PackChartAccount.objects.create(
            pack=pack,
            code=code,
            name_ar=name,
            kind=str(kind),
            statement_class=derive_statement_class(kind, [name], [code])[0],
            sort_order=position,
        )
    return country, pack


class ZeroTaxZeroInsuranceCountryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.country, cls.pack = build_zero_country()
        cls.company, cls.branch, cls.user, cls.roles = make_company(country=ZERO, currency="EGP", username="qt_admin")

    def test_pack_reports_no_income_tax_and_zero_insurance(self):
        self.assertFalse(has_income_tax(ZERO))
        config = pack_insurance_config(ZERO, on_date=datetime.date(2026, 6, 1))
        self.assertEqual(Decimal(config["employee_rate"]), Decimal("0"))
        self.assertEqual(Decimal(config["employer_rate"]), Decimal("0"))

    def test_no_tax_component_is_seeded(self):
        from hr.models import PayrollComponent

        methods = set(PayrollComponent.objects.filter(company=self.company).values_list("method", flat=True))
        self.assertNotIn(PayrollComponent.Method.PROGRESSIVE_TAX, methods)

    def test_engine_insurance_config_is_zero_not_egyptian(self):
        employee = self._employee()
        ruleset = PayrollRuleSet.objects.filter(company=self.company, is_active=True).first()
        self.assertIsNotNone(ruleset)
        stored = ruleset.configuration
        self.assertEqual(Decimal(stored["insurance"]["employee_rate"]), Decimal("0"))
        config = insurance_config_for(self.company, employee, on_date=datetime.date(2026, 6, 30), stored=stored)
        self.assertEqual(Decimal(config["employee_rate"]), Decimal("0"))
        self.assertEqual(Decimal(config["employer_rate"]), Decimal("0"))
        # نفس القراءة بلا تمرير إعدادات مخزنة: تُقرأ من مجموعة القواعد النشطة.
        self.assertEqual(insurance_config_for(self.company, employee, on_date=datetime.date(2026, 6, 30)), config)
        # أرقام مصر (11% / 18.75% / 2700–16700) لا تظهر في أي مفتاح.
        self.assertNotEqual(Decimal(config.get("employee_rate", "0")), Decimal("11"))
        self.assertNotEqual(Decimal(config.get("max_base", "0")), Decimal("16700"))

    def test_payroll_net_equals_gross_with_no_deductions(self):
        employee = self._employee()
        ruleset = PayrollRuleSet.objects.filter(company=self.company, is_active=True).first()
        self.assertIsNotNone(ruleset)
        cycle = PayrollCycle.objects.create(
            company=self.company,
            rule_set=ruleset,
            period_start=datetime.date(2026, 6, 1),
            period_end=datetime.date(2026, 6, 30),
            payment_date=datetime.date(2026, 7, 5),
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        result = PayrollResult.objects.get(cycle=cycle, employee=employee)
        self.assertEqual(result.employee_deductions_total, Decimal("0.00"))
        self.assertEqual(result.net_pay, result.earnings_total)
        self.assertEqual(result.net_pay, Decimal("10000.00"))
        codes = {line.code_snapshot: line.amount for line in result.lines.all()}
        self.assertNotIn("TAX", codes)
        for code in ("INS-EMP", "INS-EMPR"):
            if code in codes:
                self.assertEqual(codes[code], Decimal("0.00"), code)

    def _employee(self, code="QT1", basic="10000"):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar="موظف بلا ضرائب",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal(basic),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal(basic),
        )
        assign_default_components(employee)
        return employee


class EmptyInsuranceNumbersAreRefusedTests(TestCase):
    """حزمة البلد تعرّف تأمينات والمخزَّن فاضي ← رفض صريح، مش صفر صامت.

    الصفر المعلن (نسب صفرية في الحزمة) يمر وينتج صفرًا؛ الغياب التام لأرقام
    التأمينات في مجموعة القواعد يوقف الاحتساب برسالة تسمّي الناقص.
    """

    @classmethod
    def setUpTestData(cls):
        build_zero_country()

    def _cycle(self, country, configuration):
        from types import SimpleNamespace

        return SimpleNamespace(
            company=SimpleNamespace(country=country),
            rule_set=SimpleNamespace(configuration=configuration),
            period_end=datetime.date(2026, 6, 30),
            rule_configuration_snapshot=None,
        )

    def test_empty_stored_numbers_for_a_pack_with_insurance_are_refused(self):
        from django.core.exceptions import ValidationError

        from hr.services import _insurance_configuration_for

        with self.assertRaisesMessage(ValidationError, "أرقام التأمينات غير مضبوطة"):
            _insurance_configuration_for(self._cycle(ZERO, {}), None)
        with self.assertRaisesMessage(ValidationError, "أرقام التأمينات غير مضبوطة"):
            _insurance_configuration_for(self._cycle(ZERO, {"insurance": {}}), None)

    def test_zero_rate_numbers_pass_and_stay_zero(self):
        from hr.services import _insurance_configuration_for

        configuration = {"insurance": {"min_base": "0", "max_base": "0", "employee_rate": "0", "employer_rate": "0"}}
        config = _insurance_configuration_for(self._cycle(ZERO, configuration), None)
        self.assertEqual(Decimal(config["employee_rate"]), Decimal("0"))
        self.assertEqual(Decimal(config["employer_rate"]), Decimal("0"))

    def test_a_country_without_an_insurance_row_in_its_pack_is_not_refused(self):
        """بلد حزمته بلا صف تأمينات أصلًا: لا شيء يُرفض، فمفيش أرقام تُدَّعى."""
        from hr.services import _insurance_configuration_for

        config = _insurance_configuration_for(self._cycle("ZZ", {}), None)
        self.assertEqual(config, {})
