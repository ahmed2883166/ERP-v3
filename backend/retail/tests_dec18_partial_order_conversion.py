"""بند M-088 — تحويل أمر البيع جزئيًا.

كان التحويل يفوتر كل الكميات المتبقية دائمًا. الآن يقبل طلب فوترة
بند/كمية بسقف المتبقي، ويوزّع خصم المستند على حصة قيمة ما يُفوتر فعلًا
فلا يأخذ أول تحويل جزئي خصم الأمر كله.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, SalesOrder, SalesOrderLine
from retail.services import compute_order_totals, convert_order_to_invoice
from retail.tests import make_company


class PartialOrderConversionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            sku="PO-1",
            name="صنف",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def _order(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            number="SO-PO-1",
            order_date=datetime.date(2026, 12, 8),
            status=SalesOrder.Status.CONFIRMED,
            discount_total=Decimal("200"),
        )
        line = SalesOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("10"),
            invoiced_quantity=Decimal("0"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        compute_order_totals(order)
        order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return order, line

    def test_partial_conversion_takes_share_of_document_discount(self):
        order, line = self._order()
        first = convert_order_to_invoice(order, created_by=self.user, quantities={line.pk: Decimal("4")})
        first.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(first.subtotal, Decimal("400.00"))
        # حصة الخصم = 200 × 400/1000
        self.assertEqual(first.discount_total, Decimal("80.00"))
        self.assertEqual(line.invoiced_quantity, Decimal("4"))

        second = convert_order_to_invoice(order, created_by=self.user)
        second.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(second.subtotal, Decimal("600.00"))
        self.assertEqual(second.discount_total, Decimal("120.00"))
        self.assertEqual(line.invoiced_quantity, Decimal("10"))

    def test_quantity_above_remaining_is_rejected(self):
        order, line = self._order()
        with self.assertRaisesMessage(ValueError, "تتجاوز المتبقي"):
            convert_order_to_invoice(order, created_by=self.user, quantities={line.pk: Decimal("11")})

    def test_api_empty_lines_list_is_rejected_not_treated_as_full_conversion(self):
        order, _line = self._order()
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/retail/orders/{order.pk}/convert_to_invoice/", {"lines": []}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا بنود", str(resp.data))

    def test_line_not_in_order_is_rejected(self):
        order, _line = self._order()
        with self.assertRaisesMessage(ValueError, "ليس من بنود هذا الأمر"):
            convert_order_to_invoice(order, created_by=self.user, quantities={999999: Decimal("1")})
