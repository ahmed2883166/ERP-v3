"""حزمة السعودية (P2): بيانات فقط، والأرقام هي أرقام الجسر القديمة بالحرف.

هذا الملف يقفل ثلاث نقاط:
  ١. الحزمة موجودة وتُقرأ بتاريخها، وبلد السعودية صار يُختار منها.
  ٢. الأرقام والنسب والتقارير هي نفس ما كان في الكود قبل المرحلة (صفر
     تغيير سلوك)، ونسب GOSI تتبع جنسية الموظف ونظامه.
  ٣. الشجرة السعودية بنفس أكواد شجرة مصر الـ74 وترتيبها وتصنيف قوائمها،
     والأسماء سعودية في المواضع الستة التي يختلف فيها المصطلح فقط.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import DEFAULT_CHART
from accounting.statement_class import derive_statement_class
from countries.models import CountryPack, PackChartAccount
from countries.services import (
    active_pack,
    chart_for_seed,
    contract_types_for_country,
    currency_format,
    decimal_places,
    einvoice_profile,
    get_tax_pack,
    has_income_tax,
    insurance_entry_for_date,
    insurance_history_for,
    insurance_pack_version,
    insurance_report_label,
    insurance_uses_live_pack,
    insurance_valid_until,
    is_selectable_country,
    pack_insurance_config,
    report_enabled,
    selectable_country_options,
    tax_codes,
    tax_number_length,
)
from hr.services import leave_policy_for
from hr.tests import make_company
from tax.services import seed_tax_codes

# الأسماء السعودية التي تختلف عن المصرية (مصطلح الضريبة وجهة التأمينات).
SAUDI_NAME_OVERRIDES = {
    "2100": "ضريبة القيمة المضافة المستحقة",
    "2110": "ضرائب مستحقة على الرواتب",
    "2210": "اشتراكات التأمينات الاجتماعية (GOSI) مستحقة",
    "6210": "حصة صاحب العمل في التأمينات الاجتماعية (GOSI)",
    "1140": "ضريبة الاستقطاع مدينة",
    "2130": "ضريبة الاستقطاع المستحقة",
}


class SaudiPackShapeTests(TestCase):
    def setUp(self):
        self.pack = CountryPack.objects.get(version="SA-2026.1")

    def test_pack_is_active_from_the_vat_start_date(self):
        self.assertEqual(active_pack("SA", on_date=date(2018, 1, 1)).pk, self.pack.pk)
        self.assertEqual(self.pack.effective_from, date(2018, 1, 1))

    def test_no_income_tax_on_salaries(self):
        """لا ضريبة دخل على رواتب الموظفين في السعودية — من غياب قاعدة الجدول."""
        self.assertFalse(has_income_tax("SA"))
        self.assertFalse(get_tax_pack("SA")["has_income_tax"])
        self.assertIsNone(get_tax_pack("SA")["tax_table_code"])

    def test_chart_same_codes_order_and_classes_as_egypt(self):
        rows = chart_for_seed("SA")
        self.assertEqual([code for code, _n, _k in rows], [code for code, _n, _k in DEFAULT_CHART])
        pack_rows = list(PackChartAccount.objects.filter(pack=self.pack).order_by("sort_order", "code"))
        self.assertEqual(len(pack_rows), len(DEFAULT_CHART))
        for row, (code, _name, kind) in zip(pack_rows, DEFAULT_CHART):
            self.assertEqual(row.kind, str(kind))
            expected_class = derive_statement_class(kind, [row.name_ar], [code])[0]
            self.assertEqual(row.statement_class, expected_class, code)

    def test_only_the_documented_names_differ(self):
        egypt = dict((code, name) for code, name, _kind in DEFAULT_CHART)
        saudi = dict((code, name) for code, name, _kind in chart_for_seed("SA"))
        differing = {code: name for code, name in saudi.items() if egypt[code] != name}
        self.assertEqual(differing, SAUDI_NAME_OVERRIDES)

    def test_vat_codes_are_the_saudi_ones(self):
        rows = {row.code: row for row in tax_codes("SA")}
        self.assertEqual(sorted(rows), ["VAT-0-EXEMPT", "VAT-0-EXPORT", "VAT-15"])
        self.assertEqual(rows["VAT-15"].rate, Decimal("15"))
        self.assertEqual(rows["VAT-15"].category, "GENERAL")
        self.assertEqual(rows["VAT-0-EXPORT"].category, "ZERO_RATED")
        self.assertEqual(rows["VAT-0-EXEMPT"].category, "EXEMPT")
        self.assertFalse(rows["VAT-0-EXEMPT"].is_recoverable)

    def test_einvoice_profile_is_zatca(self):
        profile = einvoice_profile("SA")
        self.assertEqual(profile.authority_code, "zatca")
        self.assertEqual(profile.adapter_key, "zatca")
        self.assertEqual(profile.tax_number_length, 15)
        self.assertEqual(profile.qr_label_ar, "رمز الفاتورة الإلكترونية (ZATCA)")
        self.assertEqual(tax_number_length("SA"), 15)

    def test_country_reports(self):
        self.assertTrue(report_enabled("SA", "zakat"))
        self.assertTrue(report_enabled("SA", "insurance"))
        self.assertFalse(report_enabled("SA", "vat_return"))
        self.assertEqual(insurance_report_label("SA"), "التأمينات الاجتماعية GOSI")

    def test_currency_two_decimals(self):
        self.assertEqual(decimal_places("SAR"), 2)
        self.assertEqual(currency_format("SAR").decimal_places, 2)

    def test_country_is_selectable_from_its_pack(self):
        self.assertTrue(is_selectable_country("SA"))
        options = {row["code"]: row for row in selectable_country_options()}
        self.assertEqual(options["SA"]["currency_code"], "SAR")
        self.assertEqual(options["SA"]["name_ar"], "السعودية")

    def test_contract_types_are_the_four_saudi_ones(self):
        entries = contract_types_for_country("SA")
        self.assertEqual([item["code"] for item in entries], ["permanent", "fixed", "part_time", "other"])
        self.assertEqual([item["name_ar"] for item in entries], ["غير محدد المدة", "محدد المدة", "دوام جزئي", "أخرى"])
        self.assertTrue(entries[-1]["manual"])


class SaudiInsurancePackTests(TestCase):
    """نسب GOSI من مكوّنات الحزمة — نفس الأرقام القديمة بالحرف."""

    def test_pack_row_is_the_reviewed_2026_row(self):
        history = insurance_history_for("SA")
        self.assertEqual(len(history), 1)
        row = history[0]
        self.assertEqual((row["valid_from"], row["valid_to"]), ("2026-01-01", "2026-12-31"))
        self.assertEqual((row["min_base"], row["max_base"]), ("1500", "45000"))
        self.assertEqual((row["employee_rate"], row["employer_rate"]), ("9.75", "11.75"))
        self.assertEqual((row["hazard_rate"], row["hazard_min_base"]), ("2", "1500"))
        self.assertEqual(insurance_pack_version("SA"), "2026-01-01")
        self.assertEqual(insurance_valid_until("SA"), date(2026, 12, 31))
        self.assertTrue(insurance_uses_live_pack("SA"))

    def test_state_is_carried_forward_after_the_last_version(self):
        _entry, state = insurance_entry_for_date("SA", date(2027, 3, 1))
        self.assertEqual(state, "carried_forward")

    def test_pension_steps_follow_the_gosi_schedule(self):
        cases = {
            "2026-01-01": "10.25",
            "2026-07-01": "10.75",
            "2027-07-01": "11.25",
            "2028-07-01": "11.75",
            "2030-01-01": "11.75",
        }
        for raw, employee_rate in cases.items():
            with self.subTest(date=raw):
                config = pack_insurance_config("SA", on_date=date.fromisoformat(raw), is_new_law=True)
                self.assertEqual(config["employee_rate"], employee_rate)
        # تاريخ يسبق أول إصدار مؤرخ للحزمة يُرفض (سلوك ما قبل المرحلة نفسه).
        with self.assertRaises(ValidationError):
            pack_insurance_config("SA", on_date=date(2025, 7, 1), is_new_law=True)
        # النظام القديم ثابت 9% معاش + 0.75% ساند مهما كان التاريخ.
        old = pack_insurance_config("SA", on_date=date(2030, 1, 1), is_new_law=False)
        self.assertEqual(old["employee_rate"], "9.75")
        self.assertEqual(old["employer_rate"], "11.75")

    def test_expat_is_hazard_only_with_its_own_minimum(self):
        config = pack_insurance_config("SA", is_saudi_national=False, on_date=date(2026, 7, 15))
        self.assertEqual(config["employee_rate"], "0")
        self.assertEqual(config["employer_rate"], "2")
        self.assertEqual(config["min_base"], "400")
        self.assertEqual(config["hazard_min_base"], "400")
        self.assertEqual(config["max_base"], "45000")

    def test_company_default_insurance_is_the_pack_row(self):
        """شاشات الشركة تقرأ صف الحزمة (9.75/11.75) لا شريحة الموظف."""
        self.assertEqual(get_tax_pack("SA")["insurance"]["employee_rate"], "9.75")
        self.assertEqual(get_tax_pack("SA")["insurance"]["hazard_rate"], "2")


class SaudiCompanySeedTests(TestCase):
    """شركة سعودية جديدة تُبذر من حزمتها: أكواد ضريبة وشجرة وعتبة إجازة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR", username="sa_p2")

    def test_tax_codes_are_seeded_from_the_pack(self):
        seed_tax_codes(self.company)
        codes = sorted(self.company.tax_codes.values_list("code", flat=True))
        self.assertEqual(codes, ["VAT-0-EXEMPT", "VAT-0-EXPORT", "VAT-15"])
        self.assertEqual(seed_tax_codes(self.company).count(), 3)

    def test_chart_is_seeded_with_the_saudi_names(self):
        names = dict(self.company.accounts.values_list("code", "name_ar"))
        self.assertEqual(names["2210"], "اشتراكات التأمينات الاجتماعية (GOSI) مستحقة")
        # كل أكواد حزمة البلد موجودة في دليل الشركة (والشركة قد تزيد حساباتها).
        self.assertTrue({code for code, _n, _k in chart_for_seed("SA")} <= set(names))

    def test_leave_threshold_comes_from_the_pack(self):
        policy = leave_policy_for(self.company)
        self.assertEqual(policy.long_service_years, 5)
        self.assertEqual(policy.long_service_age, 0)
        self.assertEqual(Decimal(policy.long_service_annual_days), Decimal("30"))
        self.assertEqual(Decimal(policy.annual_days), Decimal("21"))
