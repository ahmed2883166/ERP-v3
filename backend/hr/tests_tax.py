"""اختبارات محرك الضرائب والتأمينات — شرائح قانون 7/2024 والإصدارات المؤرخة وGOSI."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from hr.models import PayrollComponent, TaxTable, TaxTableVersion
from hr.services import (
    calculate_component,
    resolve_tax_config,
    seed_egypt_tax_table,
)
from hr.tax_packs import pack_insurance_config


def _tax_component():
    return PayrollComponent(
        code="TAX",
        name_ar="ضريبة كسب العمل",
        kind=PayrollComponent.Kind.DEDUCTION,
        method=PayrollComponent.Method.PROGRESSIVE_TAX,
    )


def _insurance_component(method):
    return PayrollComponent(
        code="INS",
        name_ar="تأمينات",
        kind=(
            PayrollComponent.Kind.DEDUCTION
            if method == PayrollComponent.Method.EMPLOYEE_INSURANCE
            else PayrollComponent.Kind.EMPLOYER_SHARE
        ),
        method=method,
    )


class EgyptTaxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_egypt_tax_table()
        cls.tax_config = resolve_tax_config("EG", datetime.date(2026, 1, 31))

    def _tax(self, monthly_base):
        return calculate_component(
            _tax_component(),
            None,
            Decimal(str(monthly_base)),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            {"tax": self.tax_config},
            taxable_base=Decimal(str(monthly_base)),
        )

    def test_monthly_base_50000(self):
        # سيناريو موثّق من البرنامج القديم: وعاء شهري 50000 → 9979.17 شهريًا.
        self.assertEqual(self._tax(50000), Decimal("9979.17"))

    def test_annual_500000(self):
        # سيناريو R9-2: دخل سنوي 500000 (بلا تأمين) → 7895.83 شهريًا.
        monthly = Decimal("500000") / Decimal("12")
        self.assertEqual(self._tax(monthly), Decimal("7895.83"))

    def test_annual_2000000(self):
        # دخل سنوي 2,000,000 → وعاء خاضع 1,980,000 (بعد إعفاء 20,000):
        # 0-40,000 = 0 · 40-55,000 ×10% = 1,500 · 55-70,000 ×15% = 2,250
        # · 70-200,000 ×20% = 26,000 · 200-400,000 ×22.5% = 45,000
        # · 400,000-1,200,000 ×25% = 200,000 · 1,200,000-1,980,000 ×27.5% = 214,500
        # = 489,250 سنويًا ÷ 12 = 40,770.83 شهريًا.
        monthly = Decimal("2000000") / Decimal("12")
        self.assertEqual(self._tax(monthly), Decimal("40770.83"))

    def test_zero_taxable_base(self):
        self.assertEqual(self._tax(0), Decimal("0.00"))

    def test_boundary_600000_keeps_the_zero_band(self):
        """حد 600,000: الشريحة المعفاة 0% ما زالت مطبقة (العمود الأول في م8).

        وعاء سنوي 600,000 (620,000 ÷ 12 شهريًا ناقص إعفاء 20,000) → 124,750 سنويًا.
        """
        self.assertEqual(self._tax(Decimal("620000") / Decimal("12")), Decimal("10395.83"))

    def test_boundary_600010_keeps_the_zero_band(self):
        """600,010: الشريحة المعفاة 0% تبقى مطبقة — الجدول متصل لا أعمدة منفصلة.

        وعاء سنوي 600,010 (620,010 ÷ 12 شهريًا ناقص إعفاء 20,000):
        0-40,000 = 0 · 40-55,000 ×10% = 1,500 · 55-70,000 ×15% = 2,250
        · 70-200,000 ×20% = 26,000 · 200-400,000 ×22.5% = 45,000
        · 400,000-600,010 ×25% = 50,002.50
        = 124,752.50 سنويًا ÷ 12 = 10,396.04 شهريًا — أي 2.50 جنيه فوق
        نتيجة حد 600,000 (10,395.83) على 10 جنيه دخل إضافي، لا قفزة.
        """
        self.assertEqual(self._tax(Decimal("620010") / Decimal("12")), Decimal("10396.04"))

    def test_no_version_before_law_date(self):
        # لا إصدار سارٍ قبل 2024-03-01 → رفض صريح، لا احتساب صامت.
        with self.assertRaises(ValidationError):
            resolve_tax_config("EG", datetime.date(2024, 2, 29))

    def test_unknown_country_refused_loudly(self):
        with self.assertRaises(ValidationError):
            resolve_tax_config("XX", datetime.date(2026, 1, 31))

    def test_saudi_has_no_income_tax(self):
        self.assertIsNone(resolve_tax_config("SA", datetime.date(2026, 1, 31)))

    def test_effective_version_resolution(self):
        # إغلاق الإصدار الساري وإضافة إصدار جديد: التاريخ يختار الإصدار.
        version = TaxTableVersion.objects.get(tax_table__code="EG_INCOME_TAX", valid_to__isnull=True)
        version.valid_to = datetime.date(2024, 12, 31)
        version.save()
        table = TaxTable.objects.get(code="EG_INCOME_TAX")
        TaxTableVersion.objects.create(
            tax_table=table,
            valid_from=datetime.date(2025, 1, 1),
            valid_to=None,
            annual_personal_exemption=Decimal("30000"),
            bracket_groups=[
                {
                    "income_max": None,
                    "brackets": [
                        {"up_to": None, "rate": "10"},
                    ],
                },
            ],
        )
        old_config = resolve_tax_config("EG", datetime.date(2024, 6, 30))
        self.assertEqual(Decimal(old_config["annual_personal_exemption"]), Decimal("20000"))
        new_config = resolve_tax_config("EG", datetime.date(2025, 6, 30))
        self.assertEqual(Decimal(new_config["annual_personal_exemption"]), Decimal("30000"))
        # إصدار متداخل يُرفض عند full_clean (التحقق في clean()).
        table = TaxTable.objects.get(code="EG_INCOME_TAX")
        with self.assertRaises(ValidationError):
            overlapping = TaxTableVersion(
                tax_table=table,
                valid_from=datetime.date(2025, 6, 1),
                valid_to=None,
                annual_personal_exemption=Decimal("20000"),
                bracket_groups=[],
            )
            overlapping.full_clean()

    def test_version_overlap_refused(self):
        table = TaxTable.objects.get(code="EG_INCOME_TAX")
        with self.assertRaises(ValidationError):
            version = TaxTableVersion(
                tax_table=table,
                valid_from=datetime.date(2025, 1, 1),
                valid_to=None,
                annual_personal_exemption=Decimal("20000"),
                bracket_groups=[],
            )
            version.full_clean()


class InsuranceTests(TestCase):
    def test_egypt_insurance_capped(self):
        # أجر تأميني 30000 يُقيد عند الحد الأقصى 16700:
        # موظف 11% = 1837.00، صاحب عمل 18.75% = 3131.25.
        config = {
            "insurance": {
                "min_base": "2700",
                "max_base": "16700",
                "employee_rate": "11",
                "employer_rate": "18.75",
            }
        }
        employee = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYEE_INSURANCE),
            None,
            Decimal("30000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("30000"),
        )
        employer = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYER_INSURANCE),
            None,
            Decimal("30000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("30000"),
        )
        self.assertEqual(employee, Decimal("1837.00"))
        self.assertEqual(employer, Decimal("3131.25"))

    def test_gosi_saudi_national(self):
        # سعودي، أجر 10000: موظف 9.75% = 975، صاحب عمل 11.75% = 1175.
        config = {"insurance": pack_insurance_config("SA", is_saudi_national=True)}
        employee = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYEE_INSURANCE),
            None,
            Decimal("10000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("10000"),
        )
        employer = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYER_INSURANCE),
            None,
            Decimal("10000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("10000"),
        )
        self.assertEqual(employee, Decimal("975.00"))
        self.assertEqual(employer, Decimal("1175.00"))

    def test_gosi_expat(self):
        # غير سعودي، أجر 10000: موظف 0%، صاحب عمل 2% مخاطر = 200.
        config = {"insurance": pack_insurance_config("SA", is_saudi_national=False)}
        employee = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYEE_INSURANCE),
            None,
            Decimal("10000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("10000"),
        )
        employer = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYER_INSURANCE),
            None,
            Decimal("10000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("10000"),
        )
        self.assertEqual(employee, Decimal("0.00"))
        self.assertEqual(employer, Decimal("200.00"))

    def test_gosi_cap(self):
        # أجر 60000 يُقيد عند 45000: موظف سعودي 9.75% = 4387.50.
        config = {"insurance": pack_insurance_config("SA", is_saudi_national=True)}
        employee = calculate_component(
            _insurance_component(PayrollComponent.Method.EMPLOYEE_INSURANCE),
            None,
            Decimal("60000"),
            Decimal("30"),
            Decimal("0"),
            Decimal("30"),
            Decimal("0"),
            config,
            insurance_base=Decimal("60000"),
        )
        self.assertEqual(employee, Decimal("4387.50"))

    def test_missing_insurance_config_refused(self):
        with self.assertRaises(ValidationError):
            calculate_component(
                _insurance_component(PayrollComponent.Method.EMPLOYEE_INSURANCE),
                None,
                Decimal("10000"),
                Decimal("30"),
                Decimal("0"),
                Decimal("30"),
                Decimal("0"),
                {},
                insurance_base=Decimal("10000"),
            )
