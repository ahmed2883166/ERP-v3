"""بند ٦ من تقرير الضرائب: كود ضريبي مع نسبة صريحة مخالفة.

العيب: النسبة الصريحة كانت تتغلب على الكود بلا فحص، فكود «معفاة» (0%)
مع نسبة 14% صريحة يُرحّل ضريبة 14% تحت تصنيف «معفاة» في الإقرار —
رقم لا يطابق فئته.
"""

from decimal import Decimal

from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from retail.models import Product
from retail.serializers import ProductSerializer
from tax.models import TaxCode
from tax.services import seed_tax_codes


class TaxCodeRateMismatchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_tax_codes(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.exempt = TaxCode.objects.get(company=self.company, code="VAT-0-EXEMPT")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RATE-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("15"),
        )

    def test_exempt_code_with_explicit_rate_is_rejected(self):
        serializer = ProductSerializer(
            self.product,
            data={"tax_code": self.exempt.pk, "tax_rate": "14"},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("tax_rate", serializer.errors)

    def test_matching_rate_is_accepted(self):
        serializer = ProductSerializer(
            self.product,
            data={"tax_code": self.exempt.pk, "tax_rate": "0"},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rate_is_taken_from_code_when_not_sent(self):
        serializer = ProductSerializer(self.product, data={"tax_code": self.exempt.pk}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["tax_rate"], Decimal("0"))

    def test_helper_refuses_mismatch(self):
        from tax.services import assert_tax_rate_matches_code

        with self.assertRaises(ValueError):
            assert_tax_rate_matches_code(self.exempt, Decimal("14"))
        assert_tax_rate_matches_code(self.exempt, None)
        assert_tax_rate_matches_code(self.exempt, Decimal("0"))
