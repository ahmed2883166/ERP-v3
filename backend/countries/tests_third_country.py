"""P3 — إثبات الدولة الثالثة: دولة غير مصر والسعودية تعمل بحزمة بيانات فقط.

الدولة هنا **افتراضية** (كود XY) عمدًا: قواعد بلد حقيقي لا تُخمَّن في تست.
كل ما تحتاجه الدولة الثالثة يُبنى صفوفًا في القاعدة (بلد، حزمة، تأمينات،
أكواد ضريبة، شجرة، تقارير، فاتورة إلكترونية، قواعد مرتبات) — بلا سطر كود
يذكر كودها. هذا هو الوعد الذي بُنيت عليه حزم البلدان، وهذا ما يفحصه الملف:
شركة تُنشأ على تلك الدولة، وتُبذر من حزمتها، ويحتسب محرك المرتبات بأرقامها.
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
    chart_for_seed,
    contract_types_for_country,
    einvoice_authority,
    has_income_tax,
    iban_length,
    insurance_config,
    insurance_report_label,
    is_selectable_country,
    pack_insurance_config,
    payroll_rule,
    report_enabled,
    selectable_country_options,
    tax_codes,
    tax_number_length,
)
from hr.models import PayrollComponent
from hr.services import leave_policy_for, seed_default_components
from hr.tests import make_company

THIRD = "XY"


def build_third_country_pack():
    """دولة ثالثة كاملة — بيانات فقط، بأرقام ليست أرقام أي بلد حقيقي."""
    country, _ = Country.objects.get_or_create(
        code=THIRD,
        defaults={"name_ar": "دولة ثالثة (اختبار)", "name_en": "Thirdland", "is_active": True, "sort_order": 900},
    )
    country.is_active = True
    country.save(update_fields=["is_active"])
    pack = CountryPack.objects.create(
        country=country,
        version="XY-2026.1",
        effective_from=date(2026, 1, 1),
        status=CountryPack.Status.ACTIVE,
        source_note="حزمة اختبار — ليست قانون بلد حقيقي",
    )
    PackInsuranceVersion.objects.create(
        pack=pack,
        valid_from=date(2026, 1, 1),
        valid_to=None,
        confirmed=True,
        source="اختبار",
        min_base=Decimal("1000"),
        max_base=Decimal("20000"),
        employee_rate=Decimal("5"),
        employer_rate=Decimal("10"),
    )
    PackTaxCode.objects.create(pack=pack, code="T-10", name_ar="ضريبة عامة 10%", rate=Decimal("10"), category="GENERAL")
    PackReport.objects.create(pack=pack, report_key="insurance", enabled=True, label_ar="تأمينات الدولة الثالثة")
    PackEInvoiceProfile.objects.create(
        pack=pack,
        authority_code="xyz",
        adapter_key="xyz",
        tax_number_length=10,
        qr_label_ar="رمز الفاتورة (الدولة الثالثة)",
    )
    for key, value in (
        ("iban_length", 26),
        ("tax_number_length", 10),
        ("leave_annual", {"base_days": "21", "higher_days": "30", "threshold_years": 10, "threshold_age": 50}),
    ):
        PackPayrollRule.objects.create(pack=pack, key=key, valid_from=date(2026, 1, 1), value=value)
    # الشجرة: نفس أكواد القالب (الحسابات الرقابية التي يحتاجها المحرك)
    # بأسماء الدولة الثالثة — فلا ينقص الشركة حساب.
    from accounting.services import DEFAULT_CHART
    from accounting.statement_class import derive_statement_class

    for position, (code, name, kind) in enumerate(DEFAULT_CHART):
        PackChartAccount.objects.create(
            pack=pack,
            code=code,
            name_ar=f"{name} (XY)",
            kind=str(kind),
            statement_class=derive_statement_class(kind, [name], [code])[0],
            sort_order=position,
        )
    return country, pack


class ThirdCountryDataOnlyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.country, cls.pack = build_third_country_pack()

    def test_country_becomes_selectable_from_its_pack_alone(self):
        self.assertTrue(is_selectable_country(THIRD))
        options = {row["code"] for row in selectable_country_options()}
        self.assertIn(THIRD, options)

    def test_company_is_created_on_the_third_country(self):
        company, _branch, _user, _roles = make_company(country=THIRD, currency="EGP", username="xy_admin")
        self.assertEqual(company.country, THIRD)

    def test_chart_and_tax_codes_are_seeded_from_the_pack(self):
        company, _branch, _user, _roles = make_company(country=THIRD, currency="EGP", username="xy_seed")
        names = dict(company.accounts.values_list("code", "name_ar"))
        self.assertIn("1000", names)
        self.assertTrue(names["1000"].endswith("(XY)"))
        from tax.services import seed_tax_codes

        seed_tax_codes(company)
        self.assertEqual(sorted(company.tax_codes.values_list("code", flat=True)), ["T-10"])

    def test_engine_reads_the_third_country_numbers(self):
        config = pack_insurance_config(THIRD, on_date=date(2026, 6, 1))
        self.assertEqual(config["employee_rate"], "5")
        self.assertEqual(config["employer_rate"], "10")
        self.assertEqual(config["min_base"], "1000")
        self.assertEqual(insurance_config(THIRD, on_date=date(2026, 6, 1))["max_base"], "20000")
        self.assertEqual(tax_number_length(THIRD), 10)
        self.assertEqual(iban_length(THIRD), 26)
        self.assertEqual(einvoice_authority(THIRD), ("xyz", "رمز الفاتورة (الدولة الثالثة)"))
        self.assertEqual(insurance_report_label(THIRD), "تأمينات الدولة الثالثة")
        self.assertTrue(report_enabled(THIRD, "insurance"))
        self.assertFalse(report_enabled(THIRD, "zakat"))
        self.assertEqual([row.code for row in tax_codes(THIRD)], ["T-10"])
        self.assertEqual(len(chart_for_seed(THIRD)), len(chart_for_seed("EG")))
        self.assertEqual(contract_types_for_country(THIRD), [])

    def test_no_income_tax_without_a_rule_and_no_tax_component(self):
        """غياب قاعدة جدول الضريبة = لا ضريبة دخل، بلا شرط على كود البلد."""
        self.assertFalse(has_income_tax(THIRD))
        company, _branch, _user, _roles = make_company(country=THIRD, currency="EGP", username="xy_tax")
        seed_default_components(company)
        from hr.models import PayrollComponent as _Component

        methods = set(_Component.objects.filter(company=company).values_list("method", flat=True))
        self.assertNotIn(PayrollComponent.Method.PROGRESSIVE_TAX, methods)
        with self.assertRaises(ValidationError):
            _Component(
                company=company,
                code="TAX-X",
                name_ar="ضريبة شرائح",
                kind=PayrollComponent.Kind.DEDUCTION,
                method=PayrollComponent.Method.PROGRESSIVE_TAX,
            ).full_clean()

    def test_leave_threshold_comes_from_the_pack_rule(self):
        company, _branch, _user, _roles = make_company(country=THIRD, currency="EGP", username="xy_leave")
        policy = leave_policy_for(company)
        self.assertEqual(policy.long_service_years, 10)
        self.assertEqual(policy.long_service_age, 50)
        self.assertEqual(payroll_rule(THIRD, "leave_annual")["higher_days"], "30")

    def test_before_the_pack_start_the_country_is_refused(self):
        with self.assertRaises(ValidationError):
            pack_insurance_config(THIRD, on_date=date(2025, 12, 31))
