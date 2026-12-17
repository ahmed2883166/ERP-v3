"""كود ضريبي من شركة أخرى مرفوض على فواتير هذه الشركة (بيع وشراء)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice
from tax.models import TaxCode
from tax.services import seed_tax_codes
from tax.tests import make_company


class CrossCompanyTaxCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        # كود شركتنا (14%) وكود شركة أخرى (14% أيضًا — نفس النسبة،
        # فالرفض سببه الشركة لا النسبة).
        cls.own_code = seed_tax_codes(cls.company).get(code="VAT-14")
        cls.other_company = create_company_with_setup(name="شركة أخرى")
        cls.foreign_code = TaxCode.objects.create(
            company=cls.other_company,
            code="VAT-14",
            name="قيمة مضافة عامة 14%",
            rate=Decimal("14"),
            category=TaxCode.Category.GENERAL,
            is_recoverable=True,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _sales_body(self, code):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "1000", "tax_code": code.pk}],
        }

    def _purchase_body(self, code):
        return {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_code": code.pk}],
        }

    def test_sales_invoice_with_foreign_tax_code_refused(self):
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post("/api/retail/invoices/", self._sales_body(self.foreign_code), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)

    def test_purchase_invoice_with_foreign_tax_code_refused(self):
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(self.foreign_code), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PurchaseInvoice.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)

    def test_own_tax_code_accepted_on_both(self):
        resp = self.client.post("/api/retail/invoices/", self._sales_body(self.own_code), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["tax_code"], self.own_code.pk)
        self.assertEqual(resp.data["lines"][0]["tax_rate"], "14.00")
        resp = self.client.post("/api/purchasing/invoices/", self._purchase_body(self.own_code), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["tax_code"], self.own_code.pk)
