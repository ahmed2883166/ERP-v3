"""مراجعة 15/12/2026 — الدفعة 12 (C1): فاتورة مبيعات مسودة مرتبطة ببوالص
نقل أو أوامر خدمة.

الفاتورة التي تُنشأ من البوالص تحمل لقطات أسعارها؛ تعديل العميل أو البنود
قبل الترحيل يفصل الإيراد عن البوالص التي بُنيت عليها الفاتورة (البوليصة
تشير إلى فاتورة لعميل آخر ببنود أخرى). التعديل يُرفض: تُلغى الفاتورة
وتُنشأ من جديد من البوالص.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_company
from services.models import ServiceOrder


class LinkedInvoiceEditTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل أول", opening_balance=0)
        self.customer2 = create_customer_with_opening(company=self.company, name="عميل ثانٍ", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        self.today = str(datetime.date.today())
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice = SalesInvoice.objects.get(pk=resp.data["id"])

    def _lines_payload(self):
        return [
            {
                "product": self.product.pk,
                "quantity": "5",
                "unit_price": "100",
                "tax_rate": "0",
            }
        ]

    def test_lines_frozen_when_invoice_comes_from_waybills(self):
        from logistics.models import Waybill
        from partners.models import Supplier

        owner = Supplier.objects.create(company=self.company, name="صاحب عربية")
        Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.customer,
            owner=owner,
            origin="القاهرة",
            destination="الإسكندرية",
            client_price=Decimal("200"),
            owner_price=Decimal("150"),
            sales_invoice=self.invoice,
        )
        resp = self.client.patch(
            f"/api/retail/invoices/{self.invoice.pk}/",
            {"lines": self._lines_payload()},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.invoice.lines.count(), 1)
        self.assertEqual(self.invoice.lines.first().quantity, Decimal("2"))

    def test_customer_frozen_when_invoice_comes_from_service_order(self):
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="زيارة",
            amount=Decimal("200"),
            sales_invoice=self.invoice,
        )
        resp = self.client.patch(
            f"/api/retail/invoices/{self.invoice.pk}/",
            {"customer": self.customer2.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.customer_id, self.customer.pk)

    def test_unlinked_draft_invoice_still_editable(self):
        resp = self.client.patch(
            f"/api/retail/invoices/{self.invoice.pk}/",
            {"customer": self.customer2.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.customer_id, self.customer2.pk)
