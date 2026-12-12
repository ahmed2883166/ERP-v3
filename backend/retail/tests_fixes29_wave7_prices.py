"""fixes29 wave7 — retail: سعر الصنف لا يكون سالبًا.

الحارس في مكانين: `MinValueValidator` على الحقل (full_clean وأي سيريالايزر
مبني على الموديل)، و`CheckConstraint` في قاعدة البيانات (الاستيراد،
السكربتات، أي كتابة خدمية مباشرة). الحقول: سعر الشراء، سعر البيع،
والتكلفة المعيارية.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from retail.models import Product
from retail.tests_bundle_b import BundleBBase

PRODUCTS_URL = "/api/retail/products/"


class ProductPriceGuardTests(BundleBBase):
    def test_model_validation_rejects_negative_prices(self):
        product = Product(company=self.company, name="صنف سالب", sku="NEG-1", sale_price=Decimal("-1"))
        with self.assertRaises(ValidationError) as ctx:
            product.full_clean()
        self.assertIn("sale_price", ctx.exception.message_dict)

        product = Product(company=self.company, name="صنف سالب", sku="NEG-2", purchase_price=Decimal("-5"))
        with self.assertRaises(ValidationError) as ctx:
            product.full_clean()
        self.assertIn("purchase_price", ctx.exception.message_dict)

    def test_standard_cost_is_guarded_too(self):
        product = Product(company=self.company, name="صنف معياري", sku="NEG-6", standard_cost=Decimal("-3"))
        with self.assertRaises(ValidationError) as ctx:
            product.full_clean()
        self.assertIn("standard_cost", ctx.exception.message_dict)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    company=self.company, name="صنف معياري", sku="NEG-7", standard_cost=Decimal("-3")
                )

    def test_database_refuses_a_negative_price_written_directly(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(company=self.company, name="صنف سالب", sku="NEG-3", sale_price=Decimal("-1"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(company=self.company, name="صنف سالب", sku="NEG-4", purchase_price=Decimal("-1"))

    def test_api_rejects_a_negative_price(self):
        resp = self.client.post(
            PRODUCTS_URL,
            {"name": "صنف سالب", "sku": "NEG-5", "sale_price": "-10", "purchase_price": "-2"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Product.objects.filter(company=self.company, sku="NEG-5").exists())


class ProductImportPriceGuardTests(TestCase):
    """مسار الاستيراد: الصف بسعر سالب يُرفض كخطأ صف ولا يُنشأ."""

    def test_import_row_with_negative_price_is_skipped(self):
        from core.services import create_company_with_setup
        from import_export.services import run_import

        company = create_company_with_setup(name="شركة استيراد الأسعار")
        rows = [
            {"row_no": 2, "values": ["صنف سليم", "IMP-1", 10]},
            {"row_no": 3, "values": ["صنف سالب", "IMP-2", -5]},
        ]
        result = run_import(
            "products",
            company,
            {"name": 0, "sku": 1, "sale_price": 2},
            rows,
        )
        self.assertEqual(result["created"], 1)
        self.assertTrue(Product.objects.filter(company=company, sku="IMP-1").exists())
        self.assertFalse(Product.objects.filter(company=company, sku="IMP-2").exists())
        bad = [e for e in result["errors"] if e["row"] == 3]
        self.assertEqual(len(bad), 1, result["errors"])
        self.assertEqual(bad[0]["field"], "sale_price")
