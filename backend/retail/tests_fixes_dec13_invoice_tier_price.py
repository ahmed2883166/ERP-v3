"""بند 14: أسعار شرائح الكمية في فاتورة المبيعات (تحقق أن main يطبّقها)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from modules.services import deactivate_module
from partners.services import create_customer_with_opening
from price_lists.models import PriceList, PriceListLine
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


class InvoiceQuantityTierPriceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="P-14",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.price_list = PriceList.objects.create(company=cls.company, name="بيع", kind="SALE", is_default=True)
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, min_quantity=Decimal("1"), price=Decimal("100")
        )
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, min_quantity=Decimal("10"), price=Decimal("90")
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self, quantity, with_price=None):
        line = {"product": self.product.pk, "quantity": quantity, "discount_amount": 0}
        if with_price is not None:
            line["unit_price"] = with_price
        return self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": "CREDIT",
                "lines": [line],
            },
            format="json",
        )

    def test_quantity_tier_price_applies_without_a_sent_price(self):
        response = self._invoice(10)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(str(response.data["lines"][0]["unit_price"])), Decimal("90.00"))

    def test_invoice_falls_back_to_product_price_when_price_lists_disabled(self):
        deactivate_module(self.company, "price_lists")
        response = self._invoice(10)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(str(response.data["lines"][0]["unit_price"])), self.product.sale_price)

    def test_single_unit_keeps_the_base_tier(self):
        response = self._invoice(1)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(str(response.data["lines"][0]["unit_price"])), Decimal("100.00"))
