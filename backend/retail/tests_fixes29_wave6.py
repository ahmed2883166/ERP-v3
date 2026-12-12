"""fixes29 wave6 — retail: الباركود فريد داخل الشركة، والمنتج من شركة أخرى
يُرفض في محرك التكلفة."""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from core.services import create_company_with_setup
from retail.costing import _get_stock
from retail.models import Product
from retail.tests_bundle_b import BundleBBase


class BarcodePerCompanyTests(BundleBBase):
    def test_same_barcode_is_allowed_in_two_companies(self):
        other = create_company_with_setup(name="شركة ثانية", currency_code="EGP", country="EG")
        Product.objects.create(company=self.company, name="صنف أ", sku="BC-A1", barcode="123456")
        Product.objects.create(company=other, name="صنف ب", sku="BC-B1", barcode="123456")
        self.assertEqual(Product.objects.filter(barcode="123456").count(), 2)

    def test_same_barcode_is_rejected_inside_one_company(self):
        Product.objects.create(company=self.company, name="صنف أ", sku="BC-A1", barcode="999")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(company=self.company, name="صنف ب", sku="BC-B2", barcode="999")

    def test_many_products_without_barcode_are_allowed(self):
        before = Product.objects.filter(company=self.company, barcode__isnull=True).count()
        Product.objects.create(company=self.company, name="بدون ١", sku="BC-N1")
        Product.objects.create(company=self.company, name="بدون ٢", sku="BC-N2")
        self.assertEqual(Product.objects.filter(company=self.company, barcode__isnull=True).count(), before + 2)


class CostingProductCompanyTests(TestCase):
    def test_stock_rejects_a_product_of_another_company(self):
        company = create_company_with_setup(name="شركة أولى", currency_code="EGP", country="EG")
        other = create_company_with_setup(name="شركة ثانية", currency_code="EGP", country="EG")
        branch = company.branches.filter(is_main=True).first()
        foreign_product = Product.objects.create(
            company=other, name="صنف أجنبي", sku="BC-F1", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )
        with self.assertRaises(ValueError) as ctx:
            _get_stock(company, branch, foreign_product)
        self.assertIn("الشركة", str(ctx.exception))


class RestoreStockLayersIdempotencyTests(BundleBBase):
    def _receive_and_consume(self, product, sku, source_id):
        from retail.costing import _consume_detail, receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="purchase",
            source_id=f"RCP-{sku}",
        )
        _total, breakdown = _consume_detail(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            kind="SALE",
            source_type="sale",
            source_id=source_id,
        )
        return breakdown

    def test_two_products_on_one_document_are_both_restored(self):
        """مستند واحد بسطرين لمنتجين مختلفين: الاستعادة تعمل للسطرين.

        الحارس القديم كان مفتاحه المصدر وحده بلا المنتج، فالسطر الثاني
        كان يرفع ValueError بعد أن رجّع الأول مخزونه — أي مستند بأكثر من
        سطر كان مستحيل العكس.
        """
        from retail.costing import assert_stock_not_restored, restore_stock_layers

        first = Product.objects.create(company=self.company, name="صنف أ", sku="BC-M1", purchase_price=Decimal("10"))
        second = Product.objects.create(company=self.company, name="صنف ب", sku="BC-M2", purchase_price=Decimal("10"))
        breakdown_a = self._receive_and_consume(first, "BC-M1", "SALE-M1")
        breakdown_b = self._receive_and_consume(second, "BC-M2", "SALE-M2")
        before_a = _get_stock(self.company, self.branch, first).quantity
        before_b = _get_stock(self.company, self.branch, second).quantity

        assert_stock_not_restored(
            company=self.company,
            source_type="sales_return",
            source_id="RET-M1",
            kind="SALES_RETURN",
        )
        for product, breakdown in ((first, breakdown_a), (second, breakdown_b)):
            restore_stock_layers(
                company=self.company,
                branch=self.branch,
                product=product,
                breakdown=breakdown,
                source_type="sales_return",
                source_id="RET-M1",
            )

        self.assertEqual(_get_stock(self.company, self.branch, first).quantity, before_a + Decimal("2"))
        self.assertEqual(_get_stock(self.company, self.branch, second).quantity, before_b + Decimal("2"))
        # والحراسة نفسها ما زالت تعمل على مستوى المستند.
        with self.assertRaises(ValueError):
            assert_stock_not_restored(
                company=self.company,
                source_type="sales_return",
                source_id="RET-M1",
                kind="SALES_RETURN",
            )

    def test_second_restore_for_the_same_source_is_refused(self):
        from retail.costing import assert_stock_not_restored, _consume_detail, receive_stock, restore_stock_layers

        product = Product.objects.create(
            company=self.company, name="صنف مرتجع", sku="BC-R1", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="purchase",
            source_id="RCP-1",
        )
        _total, breakdown = _consume_detail(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            kind="SALE",
            source_type="sale",
            source_id="SALE-1",
        )
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=product,
            breakdown=breakdown,
            source_type="sales_return",
            source_id="RET-1",
        )
        with self.assertRaises(ValueError) as ctx:
            assert_stock_not_restored(
                company=self.company,
                source_type="sales_return",
                source_id="RET-1",
                kind="SALES_RETURN",
            )
        self.assertIn("بالفعل", str(ctx.exception))
