"""بنية الحزمة: دولة جديدة تُضاف ببيانات فقط، والحزمة تُقرأ بتاريخها.

هذا التست يثبت الوعد الأساسي: لا شرط بلد في الكود. دولة تجريبية (كود غير
حقيقي) تُبنى صفوفها داخل التست، فيعمل لها كل شيء: حزمة، تأمينات، أكواد
ضريبة، شجرة حسابات، تقرير، فاتورة إلكترونية — بلا سطر كود جديد. الدولة
التجريبية عمدًا ليست قانون دولة حقيقية: لا نخمّن قواعد بلد لم نتحقق منه.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from countries.models import (
    Country,
    CountryPack,
    PackChartAccount,
    PackEInvoiceProfile,
    PackInsuranceVersion,
    PackPayrollRule,
    PackReport,
    PackTaxCode,
)
from countries.services import (
    active_pack,
    chart_accounts,
    einvoice_profile,
    get_pack,
    insurance_config,
    insurance_version,
    payroll_rule,
    report_enabled,
    selectable_countries,
    tax_codes,
)

TEST_COUNTRY = "XY"


def build_test_country(code=TEST_COUNTRY, version="XY-2026.1"):
    """دولة تجريبية بحزمة كاملة — بيانات فقط."""
    country, _ = Country.objects.get_or_create(
        code=code,
        defaults={"name_ar": "دولة تجريبية", "name_en": "Testland", "is_active": True, "sort_order": 900},
    )
    pack = CountryPack.objects.create(
        country=country,
        version=version,
        effective_from=date(2026, 1, 1),
        status=CountryPack.Status.ACTIVE,
        source_note="حزمة اختبار — ليست قانون بلد حقيقي",
    )
    PackInsuranceVersion.objects.create(
        pack=pack,
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
        min_base=Decimal("1000"),
        max_base=Decimal("20000"),
        employee_rate=Decimal("5"),
        employer_rate=Decimal("10"),
    )
    PackTaxCode.objects.create(pack=pack, code="T-10", name_ar="ضريبة عامة 10%", rate=Decimal("10"), category="GENERAL")
    PackChartAccount.objects.create(pack=pack, code="1000", name_ar="النقدية", kind="asset")
    PackPayrollRule.objects.create(pack=pack, key="retirement_age", valid_from=date(2026, 1, 1), value=65)
    PackReport.objects.create(pack=pack, report_key="vat_return", enabled=True, label_ar="إقرار الضريبة")
    PackEInvoiceProfile.objects.create(
        pack=pack,
        authority_code="test",
        adapter_key="test",
        tax_number_length=10,
        qr_label_ar="رمز الفاتورة (اختبار)",
    )
    return country, pack


class ThirdCountryIsDataOnlyTests(TestCase):
    def setUp(self):
        self.country, self.pack = build_test_country()

    def test_pack_resolves_without_code(self):
        self.assertEqual(get_pack(TEST_COUNTRY).pk, self.pack.pk)

    def test_insurance_reads_from_pack(self):
        config = insurance_config(TEST_COUNTRY, on_date=date(2026, 6, 1))
        self.assertEqual(Decimal(config["employee_rate"]), Decimal("5"))
        self.assertEqual(Decimal(config["max_base"]), Decimal("20000"))
        self.assertEqual(insurance_version(TEST_COUNTRY, on_date=date(2026, 6, 1))[1], "confirmed")

    def test_after_last_version_is_carried_forward(self):
        row, state = insurance_version(TEST_COUNTRY, on_date=date(2027, 3, 1))
        self.assertEqual(state, "carried_forward")
        self.assertEqual(row.employee_rate, Decimal("5"))

    def test_before_first_version_is_rejected(self):
        with self.assertRaises(ValidationError):
            insurance_version(TEST_COUNTRY, on_date=date(2025, 12, 31))

    def test_tax_codes_chart_and_report(self):
        self.assertEqual([row.code for row in tax_codes(TEST_COUNTRY)], ["T-10"])
        self.assertEqual([row.code for row in chart_accounts(TEST_COUNTRY)], ["1000"])
        self.assertTrue(report_enabled(TEST_COUNTRY, "vat_return"))
        self.assertFalse(report_enabled(TEST_COUNTRY, "zakat"))

    def test_payroll_rule_and_einvoice_profile(self):
        self.assertEqual(payroll_rule(TEST_COUNTRY, "retirement_age"), 65)
        self.assertEqual(payroll_rule(TEST_COUNTRY, "missing_key", default="x"), "x")
        self.assertEqual(einvoice_profile(TEST_COUNTRY).tax_number_length, 10)

    def test_country_becomes_selectable(self):
        self.assertIn(TEST_COUNTRY, [row.code for row in selectable_countries()])


class PackVersioningTests(TestCase):
    """الحزمة تُقرأ بتاريخها: مسودة لا تسري، ومستقبلية لا تسري، والمنتهية تتوقف."""

    def test_draft_pack_is_not_active(self):
        country, pack = build_test_country(code="XZ", version="XZ-draft")
        pack.status = CountryPack.Status.DRAFT
        pack.save(update_fields=["status"])
        self.assertIsNone(active_pack("XZ"))

    def test_future_pack_is_not_active_yet(self):
        country, pack = build_test_country(code="XW", version="XW-2027")
        pack.effective_from = date(2027, 1, 1)
        pack.save(update_fields=["effective_from"])
        self.assertIsNone(active_pack("XW", on_date=date(2026, 6, 1)))
        self.assertEqual(active_pack("XW", on_date=date(2027, 6, 1)).pk, pack.pk)

    def test_closed_pack_stops_applying(self):
        country, pack = build_test_country(code="XV", version="XV-2026")
        pack.effective_to = date(2026, 6, 30)
        pack.save(update_fields=["effective_to"])
        self.assertIsNotNone(active_pack("XV", on_date=date(2026, 6, 30)))
        self.assertIsNone(active_pack("XV", on_date=date(2026, 7, 1)))

    def test_newer_version_wins_on_same_date(self):
        country, older = build_test_country(code="XU", version="XU-2026.1")
        newer = CountryPack.objects.create(
            country=country,
            version="XU-2026.2",
            effective_from=date(2026, 6, 1),
            status=CountryPack.Status.ACTIVE,
        )
        self.assertEqual(active_pack("XU", on_date=date(2026, 5, 31)).pk, older.pk)
        self.assertEqual(active_pack("XU", on_date=date(2026, 6, 1)).pk, newer.pk)
