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
    def test_saudi_company_gets_no_egyptian_codes_or_rates(self):
        company, _branch, _user = make_saudi_company()
        codes = seed_tax_codes(company)
        rates = seed_wht_rates(company)
        self.assertEqual(codes.count(), 0)
        self.assertEqual(rates.count(), 0)
        self.assertEqual(TaxCode.objects.filter(company=company).count(), 0)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=company).count(), 0)
        # إعادة البذر لا تضيف شيئًا.
        seed_tax_codes(company)
        seed_wht_rates(company)
        self.assertEqual(TaxCode.objects.filter(company=company).count(), 0)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=company).count(), 0)

    def test_saudi_list_endpoints_seed_nothing_egyptian(self):
        company, _branch, user = make_saudi_company()
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get("/api/tax/tax-codes/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data, [])
        resp = client.get("/api/tax/wht-rates/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data, [])
        self.assertEqual(TaxCode.objects.filter(company=company).count(), 0)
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
