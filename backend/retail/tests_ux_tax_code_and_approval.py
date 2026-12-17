"""UX-4/5: المسار المبسّط لفatورة البيع + الكود الضريبي في الصنف."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, SalesInvoice
from retail.tests import make_company
from tax.models import TaxCode


class ProductTaxCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.code = TaxCode.objects.create(company=cls.company, code="VAT14", name="قيمة مضافة 14%", rate=Decimal("14"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_tax_code_fills_product_rate(self):
        response = self.client.post(
            "/api/retail/products/",
            {"name": "صنف بكود ضريبي", "sku": "UX-TC-1", "sale_price": "100", "tax_code": self.code.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        product = Product.objects.get(pk=response.json()["id"])
        self.assertEqual(product.tax_code_id, self.code.pk)
        self.assertEqual(product.tax_rate, Decimal("14.00"))

    def test_tax_code_from_other_company_rejected(self):
        from core.services import create_company_with_setup

        other = create_company_with_setup(name="شركة أخرى")
        foreign = TaxCode.objects.create(company=other, code="VAT-OTHER", name="ضريبة أخرى", rate=Decimal("5"))
        response = self.client.post(
            "/api/retail/products/",
            {"name": "صنف", "sku": "UX-TC-2", "sale_price": "100", "tax_code": foreign.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)


class SalesInvoiceSimplifiedPathTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_default_company_posts_draft_directly(self):
        self.assertFalse(self.company.sales_invoice_approval_required)
        from retail.models import Product

        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="UX-AP-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="ux",
        )
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            invoice_date="2026-12-13",
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=cash,
        )
        from retail.models import SalesInvoiceLine

        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=1, unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        from retail.services import post_sales_invoice

        posted = post_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(posted.status, SalesInvoice.Status.POSTED)
        self.assertIsNotNone(posted.approved_at)

    def test_company_with_approval_required_still_blocks_draft(self):
        self.company.sales_invoice_approval_required = True
        self.company.save(update_fields=["sales_invoice_approval_required"])
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            invoice_date="2026-12-13",
            payment_method=SalesInvoice.PaymentMethod.CASH,
        )
        from retail.services import post_sales_invoice

        with self.assertRaises(ValueError):
            post_sales_invoice(invoice, created_by=self.user)
