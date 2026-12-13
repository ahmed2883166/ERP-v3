"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البنود 2 و7.

2: تكرار المنتج في السلة = 500، وPOS لا يبيع منتج batch/serial.
7: وردية POS: فتح مزدوج، رصيد افتتاح سالب، إغلاق بعدّ سالب.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import PosSession, Product, ProductBatch
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosSaleAndSessionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000"),
            branch=self.branch,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="POS-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.batch_product = Product.objects.create(
            company=self.company,
            name="متتبع",
            sku="POS-B",
            tracking_mode="BATCH",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="pos",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="pos-b",
        )
        self.batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="B-1",
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
        )
        self.session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
        )

    def _sale(self, items):
        return self.client.post(
            "/api/retail/pos-sale/",
            {"branch": self.branch.pk, "payment_method": "CASH", "treasury_account": self.cash.pk, "items": items},
            format="json",
        )

    def test_duplicate_product_in_cart_is_400_not_500(self):
        response = self._sale(
            [
                {"product": self.product.pk, "quantity": 1},
                {"product": self.product.pk, "quantity": 2},
            ]
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_batch_product_needs_batch(self):
        response = self._sale([{"product": self.batch_product.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400, response.content)

    def test_batch_product_sale_with_batch(self):
        response = self._sale([{"product": self.batch_product.pk, "quantity": 1, "batch": self.batch.pk}])
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["lines"][0]["batch"], self.batch.pk)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("9"))

    def test_negative_opening_balance_rejected(self):
        PosSession.objects.all().delete()
        response = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "-5"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_second_open_session_rejected(self):
        response = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "0"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_close_with_negative_counted_cash_rejected(self):
        response = self.client.post(
            f"/api/retail/pos-sessions/{self.session.pk}/close/", {"counted_cash": "-1"}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, PosSession.Status.OPEN)
