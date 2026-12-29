"""فاتورة API بلا فرع: يُملأ من الفرع النشط (بند ٢٢ — ٢٨ كانون الأول ٢٠٢٦).

حقل `branch` كان required على مستوى المسلسل، فيُرفض الطلب 400 «هذا الحقل
مطلوب» قبل أن يصل إلى `default_branch_for_create` الذي يملؤه من هيدر
الفرع النشط — خلافًا لبقية المستندات. الشاشة ترسل الفرع صراحةً فلا أثر
شاشيًا، لكن أي عميل API يرسل الهيدر وحده كان يُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.models import Customer
from retail.models import Product, SalesInvoice
from retail.tests import make_company
from warehouses.models import Warehouse


class InvoiceApiBranchDefaultTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="W1", name="مخزن", is_default=True
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="BR-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _payload(self):
        return {
            "customer": self.customer.pk,
            "invoice_date": str(datetime.date.today()),
            "payment_method": "CREDIT",
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
        }

    def test_create_without_branch_uses_the_active_branch_header(self):
        resp = self.client.post(
            "/api/retail/invoices/", self._payload(), format="json", HTTP_X_BRANCH=str(self.branch.pk)
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.json()["id"])
        self.assertEqual(invoice.branch_id, self.branch.pk)

    def test_explicit_branch_still_wins(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {**self._payload(), "branch": self.branch.pk},
            format="json",
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=resp.json()["id"]).branch_id, self.branch.pk)
