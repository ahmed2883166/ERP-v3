"""Return form quantities are independent of filters on the returns list."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from partners.models import Customer
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine


class ReturnableInvoiceLineTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = timezone.localdate()
        self.customer = Customer.objects.create(company=self.company, name="Customer")
        self.product = Product.objects.create(company=self.company, name="Product", sku="RETURN-P")
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            status=SalesInvoice.Status.POSTED,
            invoice_date=self.today - timedelta(days=4),
        )
        self.first = SalesInvoiceLine.objects.create(
            invoice=self.invoice, product=self.product, quantity=5, unit_price=100
        )
        another = Product.objects.create(company=self.company, name="Another product", sku="RETURN-P2")
        self.second = SalesInvoiceLine.objects.create(invoice=self.invoice, product=another, quantity=3, unit_price=100)

    def _returned(self, quantity, *, status=SalesReturn.Status.POSTED, line=None, header_link=True):
        document = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice if header_link else None,
            status=status,
            return_date=self.today - timedelta(days=2),
        )
        SalesReturnLine.objects.create(
            sales_return=document,
            invoice_line=line,
            product=line.product if line else self.product,
            quantity=quantity,
            unit_price=100,
        )

    def _read(self, **extra):
        response = self.client.get("/api/retail/invoices/", {"company": self.company.pk, **extra})
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        return (data["results"] if isinstance(data, dict) else data)[0]["lines"]

    def test_only_posted_returns_count_across_filters_and_legacy_links(self):
        self._returned(2, line=self.first)
        self._returned(3, line=self.second, header_link=False)
        self._returned(1)  # Legacy return linked to the invoice/product only.
        self._returned(2, line=self.first, status=SalesReturn.Status.REVERSED)
        self._returned(1, line=self.first, status=SalesReturn.Status.DRAFT)
        response = self.client.get("/api/retail/returns/", {"company": self.company.pk, "date_from": self.today})
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data["results"] if isinstance(data, dict) else data, [])
        lines = self._read(status="POSTED", include_returnable="1")
        self.assertEqual(
            {line["id"]: line.get("remaining_return_quantity") for line in lines},
            {self.first.pk: "2.000", self.second.pk: "0.000"},
        )

    def test_normal_invoice_list_does_not_include_return_form_data(self):
        self.assertNotIn("remaining_return_quantity", self._read()[0])
