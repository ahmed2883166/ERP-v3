"""تقرير ١٦ ديسمبر — القسم ٢، البند ١٣: استيراد منتج بنسبة ضريبة سالبة.

كان الاستيراد يحفظ `tax_rate=-5` كما هو (المسلسل وحده يفحصها)، فتخصم كل
فاتورة لاحقة ضريبة سالبة من 2100.
"""

from django.core.exceptions import ValidationError
from django.test import TestCase

from import_export.tests import ImportExportTestBase
from retail.models import Product


class ImportNegativeTaxRateTests(ImportExportTestBase):
    modules = ("retail",)

    def test_negative_tax_rate_is_row_error(self):
        res = self.upload(
            "products",
            ["الاسم", "الكود", "نسبة الضريبة"],
            [
                ["قلم", "TAX-1", -5],
                ["دفتر", "TAX-2", 14],
            ],
            {"name": 0, "sku": 1, "tax_rate": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 1)
        self.assertEqual(res.data["skipped"], 1)
        self.assertEqual(res.data["errors"][0]["row"], 2)
        self.assertEqual(res.data["errors"][0]["field"], "tax_rate")
        self.assertFalse(Product.objects.filter(company=self.company, sku="TAX-1").exists())
        self.assertEqual(Product.objects.get(company=self.company, sku="TAX-2").tax_rate, 14)

    def test_over_hundred_tax_rate_is_row_error(self):
        res = self.upload(
            "products",
            ["الاسم", "الكود", "نسبة الضريبة"],
            [["قلم", "TAX-3", 140]],
            {"name": 0, "sku": 1, "tax_rate": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 0)
        self.assertEqual(res.data["errors"][0]["field"], "tax_rate")

    def test_negative_price_is_row_error_not_500(self):
        res = self.upload(
            "products",
            ["الاسم", "الكود", "سعر البيع"],
            [["قلم", "TAX-4", -10]],
            {"name": 0, "sku": 1, "sale_price": 2},
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["created"], 0)
        self.assertEqual(res.data["errors"][0]["field"], "sale_price")


class ProductModelTaxRateValidationTests(TestCase):
    def test_full_clean_refuses_negative_tax_rate(self):
        from core.services import create_company_with_setup
        from core.testing import unique_company_name

        company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        product = Product(company=company, name="صنف", sku="TAX-M1", tax_rate=-5)
        with self.assertRaises(ValidationError):
            product.full_clean()
