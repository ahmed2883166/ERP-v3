"""بند M-055 (مراجعة 18/12) — قاعدة تأمين مزدوجة وحد أدنى موحد للأخطار.

١. أجر تأميني معلن 10,000 يشمل السكن، مع بند سكن معلّم «يؤثر في أجر
   التأمين»: كانت القاعدة تصير 12,000 والخصم 1,170 بدل 975 بلا تحذير.
٢. أجر 1,000: حصة صاحب العمل 166.25 كانت ناقصة 10 ريال؛ حد الأخطار
   الأدنى للسعودي الخاضع للمعاش 1,500 (GOSI FAQ10)، فالحصة 176.25.
٣. حصة صاحب العمل في الشاشة والتنبيه تُحسب بدالة المحرك نفسها، ومن نفس
   مصدر الإعدادات (الحزمة الحية للسعودية).
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from hr.models import Employee, PayrollComponent, PayrollResult, PayrollRuleSet
from hr.services import (
    calculate_component,
    calculate_payroll_cycle,
    employer_insurance_amount,
    insurance_pack_status,
    insurance_wage_gap,
    money,
)
from hr.tax_packs import pack_insurance_config
from hr.tests import HrTestBase, make_company

FEB_2027 = ("2027-02-01", "2027-02-28")


class InsuranceBaseAndHazardTests(HrTestBase):
    def _housing(self, flagged=True):
        return PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING-INS",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("2000"),
            affects_insurance_base=flagged,
        )

    def _insurance_amounts(self, employee):
        from hr.models import EmployeeComponent

        component = self._housing()
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("2000"),
            effective_from=employee.hire_date,
        )
        cycle = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(cycle, actor=self.user)
        result = PayrollResult.objects.get(cycle=cycle, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def test_declared_insurance_wage_is_not_doubled_by_a_flagged_component(self):
        from hr.models import EmployeeComponent, PayrollResult

        with_flag = self._employee(code="E801", basic="10000", insured=True, insurance_wage="10000")
        control = self._employee(code="E802", basic="10000", insured=True, insurance_wage="10000")
        component = self._housing()
        EmployeeComponent.objects.create(
            employee=with_flag,
            component=component,
            value=Decimal("2000"),
            effective_from=with_flag.hire_date,
        )
        cycle = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(cycle, actor=self.user)

        line = PayrollResult.objects.get(cycle=cycle, employee=with_flag).lines.get(code_snapshot="INS-EMP")
        control_share = (
            PayrollResult.objects.get(cycle=cycle, employee=control).lines.get(code_snapshot="INS-EMP").amount
        )
        # القاعدة هي الأجر التأميني المعلن (10,000) لا 12,000 بعد إضافة البدل.
        self.assertEqual(Decimal(line.calculation_snapshot["insurance_base"]), Decimal("10000.00"))
        self.assertEqual(line.amount, control_share, line.amount)

    def test_hazard_contribution_uses_its_own_minimum(self):
        insurance = pack_insurance_config("SA", is_saudi_national=True, on_date="2026-06-30")
        component = PayrollComponent(
            company=self.company,
            code="INS-EMPR",
            name_ar="تأمينات صاحب العمل",
            kind=PayrollComponent.Kind.EMPLOYER_SHARE,
            method=PayrollComponent.Method.EMPLOYER_INSURANCE,
        )
        amount = calculate_component(
            component,
            Decimal("0"),
            Decimal("1000"),
            Decimal("30"),
            Decimal("0"),
            30,
            Decimal("0"),
            {"insurance": insurance},
            Decimal("1000"),
            Decimal("1000"),
            None,
            {},
        )
        # السعودي خاضع للمعاش: الحد الأدنى 1500 لكل الفروع (GOSI FAQ10)،
        # فحصة صاحب العمل 11.75% × 1,500 = 176.25.
        self.assertEqual(amount, Decimal("176.25"))

    def test_hazard_contribution_is_capped_at_the_hazard_maximum(self):
        insurance = pack_insurance_config("SA", is_saudi_national=True, on_date="2026-06-30")
        from hr.services import employer_insurance_amount

        # أجر 60,000: المعاش/ساند على 45,000، والأخطار كذلك على سقفها.
        amount = employer_insurance_amount(insurance, Decimal("60000"))
        expected = Decimal("45000") * Decimal("9.75") / 100 + Decimal("45000") * Decimal("2") / 100
        self.assertEqual(amount, expected)

    def test_saudi_below_the_minimum_pays_on_the_minimum_base(self):
        insurance = pack_insurance_config("SA", is_saudi_national=True, on_date="2026-06-30")
        from hr.services import employer_insurance_amount

        # أجر 800: كل الفروع على 1,500 → 11.75% = 176.25 (لا 166.25).
        self.assertEqual(employer_insurance_amount(insurance, Decimal("800")), Decimal("176.25"))

    def test_expat_hazard_base_uses_the_400_minimum(self):
        insurance = pack_insurance_config("SA", is_saudi_national=False, on_date="2026-06-30")
        from hr.services import employer_insurance_amount

        # غير السعودي غير خاضع للمعاش: الأخطار 2% على الأجر بحد أدنى 400.
        self.assertEqual(employer_insurance_amount(insurance, Decimal("300")), Decimal("8.00"))

    def test_new_law_saudi_rate_still_splits_the_hazard(self):
        insurance = pack_insurance_config("SA", is_saudi_national=True, on_date="2026-06-30", is_new_law=True)
        from hr.services import employer_insurance_amount

        # النظام الجديد: النسبة الكلية لصاحب العمل تنقسم معاش/ساند + أخطار،
        # والمجموع على أجر أعلى من الحدين = النسبة الكلية × الأجر.
        amount = employer_insurance_amount(insurance, Decimal("10000"))
        expected = Decimal("10000") * Decimal(str(insurance["employer_rate"])) / 100
        self.assertEqual(amount, expected)

    def test_egypt_employer_share_is_unchanged_by_the_hazard_split(self):
        insurance = pack_insurance_config("EG", on_date="2026-06-30")
        from hr.services import employer_insurance_amount

        # مصر بلا أخطار منفصلة: الحصة = النسبة الكلية على القاعدة المقيدة.
        self.assertEqual(
            employer_insurance_amount(insurance, Decimal("10000")),
            Decimal("10000") * Decimal(str(insurance["employer_rate"])) / 100,
        )


class InsuranceShareSingleDefinitionTests(TestCase):
    """حصة صاحب العمل تُحسب بدالة المحرك وحدها في كل شاشة وتنبيه (M-055/٧).

    شاشة إعدادات التأمينات وتنبيه «أجر التأمين أقل من الأساسي» كانا يحسبان
    الحصة بالنسبة المسطحة ويقرآن إعدادات الشركة المخزنة، فيعرضان ١٦٦٫٢٥
    والمحرك يحسب ١٧٦٫٢٥ — رقمان لنفس الموظف في نفس الشهر.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR")
        cls.ruleset = PayrollRuleSet.objects.get(company=cls.company)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _saudi(self, code="SA01", basic="3000", insurance_wage="1000"):
        return Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar="موظف سعودي",
            branch=self.branch,
            hire_date=date(2026, 1, 1),
            basic_salary=Decimal(basic),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal(insurance_wage),
            is_saudi_national=True,
        )

    def _old_ruleset_without_hazard_keys(self):
        # حزمة قديمة: نسب النظام القديم بلا مفاتيح أخطار ولا إصدار حديث.
        self.ruleset.configuration = {
            "insurance": {
                "min_base": "400",
                "max_base": "45000",
                "employee_rate": "9.75",
                "employer_rate": "11.75",
            },
            "insurance_version": "2020-01-01",
        }
        self.ruleset.save(update_fields=("configuration",))

    def test_wage_gap_uses_the_engine_employer_share_not_a_flat_rate(self):
        employee = self._saudi()
        gap = insurance_wage_gap(employee)
        insurance = pack_insurance_config("SA", is_saudi_national=True)
        employer_expected = employer_insurance_amount(insurance, Decimal("3000")) - employer_insurance_amount(
            insurance, Decimal("1000")
        )
        flat = (Decimal("3000") - Decimal("1000")) * Decimal(str(insurance["employer_rate"])) / Decimal("100")
        self.assertEqual(gap["employer_monthly_gap"], money(employer_expected))
        self.assertNotEqual(gap["employer_monthly_gap"], money(flat))
        self.assertEqual(gap["monthly_gap"], money(gap["employee_monthly_gap"] + gap["employer_monthly_gap"]))

    def test_settings_preview_reads_the_live_pack_not_the_stored_ruleset(self):
        employee = self._saudi(code="SA02")
        self._old_ruleset_without_hazard_keys()
        resp = self.client.get(f"/api/hr/insurance-settings/?employee={employee.pk}&on=2026-06-30")
        self.assertEqual(resp.status_code, 200, resp.content)
        insurance = pack_insurance_config("SA", is_saudi_national=True, on_date=date(2026, 6, 30))
        expected = employer_insurance_amount(insurance, Decimal("1000"))
        self.assertEqual(Decimal(resp.data["employer_share"]), money(expected))
        self.assertEqual(Decimal(resp.data["hazard_rate"]), Decimal("2.00"))
        # ما كانت الشاشة تعرضه من الأرقام المخزنة القديمة (بلا أخطار): 117.50
        stored_flat = Decimal("1000") * Decimal("11.75") / Decimal("100")
        self.assertNotEqual(Decimal(resp.data["employer_share"]), stored_flat)

    def test_hazard_columns_appear_only_for_saudi_payloads(self):
        """تقرير التأمين: عمودا الأخطار للسعودية بس — في مصر بلا فرع أخطار."""
        from reports.export_specs import _social_insurance

        def column_keys(country):
            document = _social_insurance({"country": country, "rows": [], "totals": {}})
            return {column.key for column in document.sections[0].columns}

        self.assertIn("hazard_base", column_keys("SA"))
        self.assertIn("hazard_rate", column_keys("SA"))
        self.assertNotIn("hazard_base", column_keys("EG"))
        self.assertNotIn("hazard_rate", column_keys("EG"))
        for key in ("insurance_base", "employee_share", "employer_share"):
            self.assertIn(key, column_keys("EG"))
            self.assertIn(key, column_keys("SA"))

    def test_insurance_report_config_comes_from_the_engine_source(self):
        """تقرير التأمين: كل المفاتيح من مصدر المحرك، لا نسبة مخزنة مع حد حي."""
        from types import SimpleNamespace

        from reports.services import _insurance_config

        employee = self._saudi(code="SA03")
        self._old_ruleset_without_hazard_keys()
        cycle = SimpleNamespace(
            rule_set_id=self.ruleset.pk,
            rule_set=self.ruleset,
            company=self.company,
            period_end=date(2026, 6, 30),
        )
        cfg = _insurance_config(cycle, employee)
        live = pack_insurance_config("SA", is_saudi_national=True, on_date=date(2026, 6, 30))
        self.assertEqual(cfg["min_base"], Decimal(str(live["min_base"])))
        self.assertEqual(cfg["employer_rate"], Decimal(str(live["employer_rate"])))
        self.assertEqual(cfg["employee_rate"], Decimal(str(live["employee_rate"])))
        self.assertEqual(cfg["hazard_rate"], Decimal(str(live["hazard_rate"])))
        # الحد الأدنى المخزن كان 400 (حزمة قديمة) والحي 1500: الصف يتبع الحي.
        self.assertEqual(cfg["min_base"], Decimal("1500"))

    # نفس تثبيت التاريخ: حزمة ٢٠٢٦ تنتهي ٣١ ديسمبر، وبعدها التنبيه بحق.
    @override_settings(TEST_TODAY=date(2026, 12, 20))
    def test_saudi_pack_version_change_raises_no_warning(self):
        self._old_ruleset_without_hazard_keys()
        status = insurance_pack_status(self.company)
        self.assertTrue(status["checked"])
        self.assertFalse(status["stale"])
        self.assertEqual(status["message"], "")
        resp = self.client.get(f"/api/hr/payroll-rule-sets/{self.ruleset.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["insurance_pack_warning"], "")
