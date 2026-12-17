"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البنود 1 و10 و11.

1: شريحة الكمية لا تُطبَّق إلا في POS (فاتورة/عرض/أمر بكمية 10 يأخذ سعر شريحة 1).
10: فوترة أمر مسودة مسموحة، وإلغاء أمر مُفوتر جزئيًا مسموح.
11: سعر صريح صفر يُستبدل بسعر القائمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from price_lists.models import PriceList, PriceListLine
from retail.costing import receive_stock
from retail.models import Product, SalesOrder
from retail.tests import make_company


class SalesDocumentGuardsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="SD-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="sd",
        )
        cls.price_list = PriceList.objects.create(company=cls.company, name="شرائح", kind="SALE", is_default=True)
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, price=Decimal("20"), min_quantity=Decimal("1")
        )
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, price=Decimal("15"), min_quantity=Decimal("10")
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _order(self, **line):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "order_date": self.today,
            "price_list": self.price_list.pk,
            "lines": [dict({"product": self.product.pk, "quantity": "10", "tax_rate": "0"}, **line)],
        }
        return self.client.post("/api/retail/orders/", body, format="json")

    def test_quantity_tier_applies_to_sales_order(self):
        response = self._order()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(response.data["lines"][0]["unit_price"]), Decimal("15.00"))

    def test_quantity_tier_applies_to_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": self.today,
            "price_list": self.price_list.pk,
            "payment_method": "CREDIT",
            "lines": [{"product": self.product.pk, "quantity": "10", "tax_rate": "0"}],
        }
        response = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(response.data["lines"][0]["unit_price"]), Decimal("15.00"))

    def test_tier_price_sent_by_ui_is_not_treated_as_price_change(self):
        # الواجهة ترسل سعر الشريحة الصحيح: لا تُطلب صلاحية اعتماد.
        response = self._order(unit_price="15")
        self.assertEqual(response.status_code, 201, response.content)

    def test_explicit_zero_price_is_kept(self):
        response = self._order(unit_price="0")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(response.data["lines"][0]["unit_price"]), Decimal("0.00"))

    def test_draft_order_conversion_refused_until_confirmed(self):
        # القرار الحالي (دفعة 4 ثم دفعة 5): أمر المسودة يُؤكَّد أولًا، فلا
        # تُثبَّت فوترة بيع لم يوافق عليه أحد. بعد التأكيد يمرّ التحويل.
        order_id = self._order().data["id"]
        response = self.client.post(f"/api/retail/orders/{order_id}/convert_to_invoice/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("أمر بيع مسودة", response.content.decode())
        confirm = self.client.post(f"/api/retail/orders/{order_id}/confirm/", {}, format="json")
        self.assertEqual(confirm.status_code, 200, confirm.content)
        response = self.client.post(f"/api/retail/orders/{order_id}/convert_to_invoice/", {}, format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_cancel_after_partial_invoice_is_rejected(self):
        order_id = self._order().data["id"]
        self.client.post(f"/api/retail/orders/{order_id}/confirm/", {}, format="json")
        response = self.client.post(f"/api/retail/orders/{order_id}/convert_to_invoice/", {}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        cancel = self.client.post(f"/api/retail/orders/{order_id}/cancel/", {}, format="json")
        self.assertEqual(cancel.status_code, 400, cancel.content)
        self.assertNotEqual(SalesOrder.objects.get(pk=order_id).status, SalesOrder.Status.CANCELLED)
