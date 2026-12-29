"""شجرة الحسابات وأرقام التحقق والتسميات: من الحزمة، بنفس القيم بالحرف.

الشجرة تحديدًا لا يجوز أن يتغيّر فيها شيء: نفس الـ73 حسابًا، نفس الأكواد،
نفس الأسماء، نفس الترتيب. أي فرق هنا يعني ميزانية شركة قائمة تتغيّر، ولو
كان الفرق حرفًا في اسم حساب.
"""

from django.test import TestCase

from accounting.services import DEFAULT_CHART
from countries.services import (
    chart_for_seed,
    einvoice_authority,
    iban_length,
    insurance_authority_name,
    insurance_report_label,
    is_selectable_country,
    tax_number_length,
)
from core.views import CompanyViewSet
from hr.insurance_settlement import DEFAULT_AUTHORITY_NAME
from hr.payslips import IBAN_LENGTHS
from printing.documents import EINVOICE_AUTHORITY_LABELS


class EgyptChartFromPackTests(TestCase):
    def test_chart_identical_to_default_chart(self):
        """نفس القائمة بنفس الترتيب: الكود والاسم والنوع، صفًّا بصف."""
        self.assertEqual(chart_for_seed("EG"), list(DEFAULT_CHART))

    def test_chart_has_77_unique_codes(self):
        rows = chart_for_seed("EG")
        # 77 بعد 4315 «إيرادات باقات منتهية» (countries/0004) و1130 «شيكات
        # برسم التحصيل» (countries/0005)، و4235/4240 لتعجيل سداد الأقساط
        # (countries/0007) في حزمة مصر.
        self.assertEqual(len(rows), 77)
        self.assertEqual(len({code for code, _name, _kind in rows}), 77)


class EgyptVerificationNumbersTests(TestCase):
    def test_tax_number_length_matches_code(self):
        self.assertEqual(tax_number_length("EG"), CompanyViewSet.TAX_NUMBER_LENGTHS["EG"])

    def test_iban_length_matches_code(self):
        self.assertEqual(iban_length("EG"), IBAN_LENGTHS["EG"])

    def test_einvoice_authority_matches_code(self):
        self.assertEqual(einvoice_authority("EG"), EINVOICE_AUTHORITY_LABELS["EG"])

    def test_insurance_labels(self):
        self.assertEqual(insurance_report_label("EG"), "التأمينات الاجتماعية")
        self.assertEqual(insurance_authority_name("EG"), DEFAULT_AUTHORITY_NAME)

    def test_selectable_countries(self):
        self.assertTrue(is_selectable_country("EG"))
        # السعودية بلا حزمة بعد، لكن لها حزمة في الكود (الجسر) — تبقى قابلة للاختيار.
        self.assertTrue(is_selectable_country("SA"))
        self.assertFalse(is_selectable_country("AE"))
        self.assertFalse(is_selectable_country("ZZ"))


class SaudiPackKeepsOldValuesTests(TestCase):
    """السعودية بعد حزمتها (P2): نفس أرقام الكود القديمة بالحرف، من الحزمة.

    الشجرة استثناء مقصود: نفس الأكواد والترتيب والنوع وتصنيف القوائم،
    والأسماء سعودية حيث يختلف المصطلح — وهذا ما يفحصه `tests_saudi_pack`.
    """

    def test_verification_numbers_come_from_the_pack(self):
        self.assertEqual(tax_number_length("SA"), CompanyViewSet.TAX_NUMBER_LENGTHS["SA"])
        self.assertEqual(iban_length("SA"), IBAN_LENGTHS["SA"])
        self.assertEqual(einvoice_authority("SA"), EINVOICE_AUTHORITY_LABELS["SA"])
        self.assertEqual(insurance_report_label("SA"), "التأمينات الاجتماعية GOSI")
        # اسم جهة التأمينات صار من الحزمة: المؤسسة العامة للتأمينات الاجتماعية.
        self.assertEqual(insurance_authority_name("SA"), "المؤسسة العامة للتأمينات الاجتماعية")

    def test_chart_has_the_same_codes_as_the_template(self):
        rows = chart_for_seed("SA")
        self.assertEqual([code for code, _name, _kind in rows], [code for code, _name, _kind in DEFAULT_CHART])

    def test_unknown_country_has_no_verification_values(self):
        self.assertIsNone(tax_number_length("ZZ"))
        self.assertIsNone(iban_length("ZZ"))
        self.assertIsNone(einvoice_authority("ZZ"))
