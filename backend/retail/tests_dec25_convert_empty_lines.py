"""بند #355 — `lines: []` في الفوترة الجزئية طلب فارغ لا «فوترة الكل».

قبل الإصلاح كان المدقق يحوّل أي قيمة فاضية إلى None، والـView يقرأ None
كـ«فوتر كل المتبقي» — فضغطة خاطئة على «تحويل» بلا سطور تُفوتر الأمر كله.
الفرق المطلوب: غياب الحقل = كل المتبقي (السلوك القديم)، و`[]` = 400.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesOrder, SalesOrderLine
from retail.tests import make_company


class ConvertEmptyLinesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل فارغ", opening_balance=0)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="EMPTY-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-EMPTY-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        self.line = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("7"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _convert(self, payload):
        return self.client.post(
            f"/api/retail/orders/{self.order.pk}/convert_to_invoice/",
            payload,
            format="json",
        )

    def test_empty_lines_is_refused_and_invoices_nothing(self):
        resp = self._convert({"lines": []})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سطرًا واحدًا على الأقل", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(sales_order=self.order).exists())
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("0"))

    def test_missing_lines_still_invoices_all_remaining(self):
        resp = self._convert({})
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.json()["id"])
        self.assertEqual(invoice.lines.get().quantity, Decimal("7"))
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("7"))
