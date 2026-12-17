"""fixes22 F (بند 10): حد أدنى للكمية والسعر/التكلفة في مسلسَلي بند الفاتورة."""

from django.test import TestCase

from core.tests_branch_scoping import make_company
from purchasing.serializers import PurchaseInvoiceLineSerializer
from retail.models import Product
from retail.serializers import SalesInvoiceLineSerializer


class InvoiceLineMinValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="F22F-1", sale_price="100", purchase_price="80"
        )

    def _sales(self, **over):
        data = {"product": self.product.pk, "quantity": "1", "unit_price": "100"}
        data.update(over)
        return SalesInvoiceLineSerializer(data=data)

    def _purchase(self, **over):
        data = {"product": self.product.pk, "quantity": "1", "unit_cost": "80"}
        data.update(over)
        return PurchaseInvoiceLineSerializer(data=data)

    def test_sales_line_rejects_zero_and_negative_quantity_and_price(self):
        for over, field in [
            ({"quantity": "0"}, "quantity"),
            ({"quantity": "-1"}, "quantity"),
            ({"unit_price": "-0.01"}, "unit_price"),
            ({"price": "-5", "unit_price": "100"}, "price"),
        ]:
            ser = self._sales(**over)
            self.assertFalse(ser.is_valid(), over)
            self.assertIn(field, ser.errors)

    def test_purchase_line_rejects_zero_and_negative_quantity_and_cost(self):
        for over, field in [
            ({"quantity": "0"}, "quantity"),
            ({"quantity": "-2"}, "quantity"),
            ({"unit_cost": "-0.01"}, "unit_cost"),
        ]:
            ser = self._purchase(**over)
            self.assertFalse(ser.is_valid(), over)
            self.assertIn(field, ser.errors)

    def test_valid_lines_still_accepted_including_zero_price(self):
        self.assertTrue(self._sales(quantity="0.001", unit_price="0").is_valid())
        self.assertTrue(self._purchase(quantity="0.001", unit_cost="0").is_valid())
