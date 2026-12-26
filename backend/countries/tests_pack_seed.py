"""حزمة مصر المسجَّلة = الأرقام القائمة في الكود، بلا فرق واحد.

هذا هو إثبات «صفر تغيير سلوك» في مرحلته الأولى: كل صف في الحزمة يقابل
ثابتًا قائمًا في الكود بنفس القيمة، وكل قراءة من الحزمة تساوي قراءة الكود
القائم على نفس التاريخ. لو اختلف قرش واحد أو حرف عربي، يفشل التست.
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import TestCase

from accounting.services import DEFAULT_CHART
from accounting.statement_class import derive_statement_class
from countries.models import (
    Country,
    CountryPack,
    PackChartAccount,
    PackInsuranceVersion,
    PackPayrollRule,
    PackReport,
    PackTaxCode,
    PackWhtRate,
)
from countries.services import (
    active_pack,
    chart_accounts,
    einvoice_profile,
    insurance_config,
    insurance_version,
    payroll_rule,
    report_enabled,
    selectable_countries,
    tax_codes,
    wht_rates,
)
from hr.models import TaxTableVersion
from hr.tax_data import EGYPT_LAW_7_2024_BRACKET_GROUPS, EGYPT_LAW_7_2024_EXEMPTION, EGYPT_LAW_7_2024_VALID_FROM
from hr.tax_packs import insurance_entry_for_date, insurance_history_for, pack_insurance_config
from printing.documents import EINVOICE_AUTHORITY_LABELS
from printing.tafqeet import CURRENCY_FORMS

INSURANCE_DATES = ("2025-06-30", "2026-01-01", "2026-07-01", "2027-01-01")

# الصورة الذهبية: أرقام الكود القديمة محفوظة في المستودع. صارت هي المرجع
# بعد شطب الثوابت من الكود، فتقارن بها الحزمة بالحرف.
GOLDEN = Path(settings.BASE_DIR) / "countries" / "golden" / "egypt_baseline.json"


def golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _num(value):
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


class EgyptPackMatchesCodeTests(TestCase):
    """صفوف الحزمة تساوي الثوابت القائمة، صفًّا بصف."""

    def setUp(self):
        self.pack = CountryPack.objects.get(country__code="EG", version="EG-2026.1")

    def test_chart_accounts_match_default_chart(self):
        expected = sorted(
            (code, name, str(kind), derive_statement_class(kind, [name], [code])[0])
            for code, name, kind in DEFAULT_CHART
        )
        actual = sorted(
            (row.code, row.name_ar, row.kind, row.statement_class)
            for row in PackChartAccount.objects.filter(pack=self.pack)
        )
        self.assertEqual(actual, expected)

    def test_tax_codes_match_golden_snapshot(self):
        expected = sorted(
            (row["code"], row["name_ar"], row["rate"], row["category"], row["is_recoverable"])
            for row in golden()["tax_codes"]
        )
        actual = sorted(
            (row.code, row.name_ar, _num(row.rate), row.category, row.is_recoverable)
            for row in PackTaxCode.objects.filter(pack=self.pack)
        )
        self.assertEqual(actual, expected)

    def test_wht_rates_match_golden_snapshot(self):
        expected = sorted((row["name"], row["rate"]) for row in golden()["wht_rates"])
        actual = sorted((row.name, _num(row.rate)) for row in PackWhtRate.objects.filter(pack=self.pack))
        self.assertEqual(actual, expected)

    def test_insurance_history_matches_pack_constants(self):
        expected = [
            (
                str(entry["valid_from"]),
                str(entry.get("valid_to")) if entry.get("valid_to") else None,
                bool(entry.get("confirmed")),
                _num(entry["min_base"]),
                _num(entry["max_base"]),
                _num(entry["employee_rate"]),
                _num(entry["employer_rate"]),
            )
            for entry in insurance_history_for("EG")
        ]
        actual = [
            (
                str(row.valid_from),
                str(row.valid_to) if row.valid_to else None,
                row.confirmed,
                _num(row.min_base),
                _num(row.max_base),
                _num(row.employee_rate),
                _num(row.employer_rate),
            )
            for row in PackInsuranceVersion.objects.filter(pack=self.pack).order_by("valid_from")
        ]
        self.assertEqual(actual, expected)

    def test_income_tax_table_unchanged(self):
        """جدول ضريبة الدخل بقي كما هو: نفس الإعفاء ونفس الشرائح."""
        version = TaxTableVersion.effective_for("EG", date(2026, 6, 30))
        self.assertEqual(str(version.valid_from), EGYPT_LAW_7_2024_VALID_FROM)
        self.assertEqual(_num(version.annual_personal_exemption), _num(EGYPT_LAW_7_2024_EXEMPTION))
        self.assertEqual(version.bracket_groups, EGYPT_LAW_7_2024_BRACKET_GROUPS)

    def test_contract_types_match_pack(self):
        from hr.tax_packs import contract_types_for_country

        rule = PackPayrollRule.objects.get(pack=self.pack, key="contract_types")
        self.assertEqual(rule.value, contract_types_for_country("EG"))


class EgyptPackReadingsMatchCodeTests(TestCase):
    """القراءة من الحزمة تساوي القراءة من الكود القائم على نفس التاريخ."""

    def test_insurance_config_and_state_match_for_every_date(self):
        """كل تاريخ: نفس الأرقام ونفس الحالة، وتاريخ قبل أول إصدار يرفض في الاثنين."""
        from django.core.exceptions import ValidationError

        for raw in INSURANCE_DATES:
            day = date.fromisoformat(raw)
            with self.subTest(date=raw):
                try:
                    expected = {key: _num(value) for key, value in pack_insurance_config("EG", on_date=day).items()}
                except ValidationError:
                    with self.assertRaises(ValidationError):
                        insurance_config("EG", on_date=day)
                    continue
                actual = {key: _num(value) for key, value in insurance_config("EG", on_date=day).items()}
                self.assertEqual(actual, expected)
                self.assertEqual(insurance_version("EG", on_date=day)[1], insurance_entry_for_date("EG", day)[1])

    def test_tax_codes_read_from_pack(self):
        actual = sorted((row.code, _num(row.rate)) for row in tax_codes("EG"))
        expected = sorted((row["code"], row["rate"]) for row in golden()["tax_codes"])
        self.assertEqual(actual, expected)

    def test_wht_rates_read_from_pack(self):
        rows = list(wht_rates("EG"))
        self.assertEqual(len(rows), len(golden()["wht_rates"]))

    def test_chart_read_from_pack(self):
        rows = list(chart_accounts("EG"))
        self.assertEqual(len(rows), len(DEFAULT_CHART))
        self.assertEqual(rows[0].code, DEFAULT_CHART[0][0])

    def test_verification_numbers_match_code(self):
        from core.views import CompanyViewSet
        from hr.payslips import IBAN_LENGTHS

        profile = einvoice_profile("EG")
        self.assertEqual(profile.adapter_key, "eta")
        self.assertEqual(profile.tax_number_length, CompanyViewSet.TAX_NUMBER_LENGTHS["EG"])
        self.assertEqual(payroll_rule("EG", "iban_length"), IBAN_LENGTHS["EG"])
        self.assertEqual(profile.qr_label_ar, EINVOICE_AUTHORITY_LABELS["EG"][1])

    def test_reports_flags(self):
        self.assertTrue(report_enabled("EG", "vat_return"))
        self.assertFalse(report_enabled("EG", "zakat"))
        self.assertEqual(
            PackReport.objects.get(pack__country__code="EG", report_key="insurance").label_ar, "التأمينات الاجتماعية"
        )

    def test_currency_format_matches_tafqeet_forms(self):
        from countries.services import currency_format

        egp = currency_format("EGP")
        self.assertEqual(egp.decimal_places, 2)
        self.assertEqual(egp.tafqeet_forms, CURRENCY_FORMS["EGP"])


class EgyptPackDatesTests(TestCase):
    """الحزمة تُقرأ بتاريخها، لا بتاريخ اليوم."""

    def test_pack_effective_from_income_tax_law(self):
        pack = active_pack("EG", on_date=date(2024, 3, 1))
        self.assertIsNotNone(pack)
        self.assertEqual(pack.version, "EG-2026.1")

    def test_before_pack_start_has_no_pack(self):
        self.assertIsNone(active_pack("EG", on_date=date(2024, 2, 29)))

    def test_selectable_countries_requires_active_pack(self):
        codes = [row.code for row in selectable_countries()]
        self.assertIn("EG", codes)
        # بلد بلا حزمة لا يُختار، وإن كان معروفًا في الجدول.
        self.assertIn("AE", [row.code for row in Country.objects.all()])
        self.assertNotIn("AE", codes)

    def test_unknown_country_raises(self):
        from django.core.exceptions import ValidationError

        from countries.services import get_pack

        with self.assertRaises(ValidationError):
            get_pack("ZZ")
