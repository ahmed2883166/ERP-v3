"""بذر الضرائب المصرية للشركات المصرية فقط — لا للسعودية/غيرها."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from tax.models import TaxCode, WithholdingTaxRate
from tax.services import seed_tax_codes, seed_wht_rates


def make_saudi_company():
    company = create_company_with_setup(name="شركة سعودية", currency_code="SAR", country="SA")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin-sa", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class NonEgyptianSeedTests(TestCase):
    def test_saudi_company_gets_its_own_pack_codes_not_egyptian(self):
        """حزمة السعودية (P2): الشركة السعودية تُبذر بأكواد حزمتها لا بأكواد مصر.

        قبل P2 كانت السعودية بلا حزمة فكان البذر يعطيها صفرًا. الآن لها
        حزمتها: ثلاثة أكواد قيمة مضافة سعودية (15% وسعر صفر ومعفاة)، وأكواد
        مصر (14% وجدول 5%) لا تظهر عندها. النسب المصرية ممنوعة هنا صراحةً.
        """
        company, _branch, _user = make_saudi_company()
        seed_tax_codes(company)
        seed_wht_rates(company)
        codes = {row.code: row.rate for row in TaxCode.objects.filter(company=company)}
        self.assertEqual(
            codes,
            {"VAT-15": Decimal("15"), "VAT-0-EXPORT": Decimal("0"), "VAT-0-EXEMPT": Decimal("0")},
        )
        self.assertNotIn("VAT-14", codes)
        self.assertNotIn("VAT-5-SCHEDULE", codes)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=company).count(), 0)
        # إعادة البذر لا تضيف شيئًا (نفس الثلاثة).
        seed_tax_codes(company)
        seed_wht_rates(company)
        self.assertEqual(TaxCode.objects.filter(company=company).count(), 3)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=company).count(), 0)

    def test_saudi_list_endpoints_return_only_its_pack_codes(self):
        company, _branch, user = make_saudi_company()
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get("/api/tax/tax-codes/")
        self.assertEqual(resp.status_code, 200, resp.content)
        returned = {row["code"] for row in resp.data}
        self.assertEqual(returned, {"VAT-15", "VAT-0-EXPORT", "VAT-0-EXEMPT"})
        self.assertNotIn("VAT-14", returned)
        self.assertNotIn("VAT-5-SCHEDULE", returned)
        resp = client.get("/api/tax/wht-rates/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data, [])
        self.assertEqual(TaxCode.objects.filter(company=company).count(), 3)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=company).count(), 0)

    def test_egyptian_company_still_gets_eg_defaults(self):
        company = create_company_with_setup(name="شركة مصرية", currency_code="EGP", country="EG")
        codes = seed_tax_codes(company)
        rates = seed_wht_rates(company)
        self.assertEqual({c.code for c in codes}, {"VAT-14", "VAT-0-EXPORT", "VAT-0-EXEMPT", "VAT-5-SCHEDULE"})
        self.assertEqual(
            {r.name: r.rate for r in rates},
            {"توريدات": Decimal("1"), "خدمات": Decimal("3"), "مهن حرة واستشارات": Decimal("5")},
        )
