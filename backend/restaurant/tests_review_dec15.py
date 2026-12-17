"""مراجعة 15/12/2026 — الدفعة 12 (المطعم): ترحيل طلب مدفوع يختار أول خزينة
نقدية بلا فحص نشاط/عملة، والفشل يصل 500 بدل رسالة مفهومة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from restaurant.models import RestaurantOrder
from restaurant.tests import make_company
from treasury.models import TreasuryAccount


class RestaurantTreasurySelectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # الخزينة النقدية الوحيدة موقوفة: لا خزينة صالحة للترحيل.
        TreasuryAccount.objects.filter(company=cls.company).update(is_active=False)
        cls.order = RestaurantOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            table_number="9",
            status=RestaurantOrder.Status.SERVED,
            total_amount=Decimal("250.00"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_inactive_treasury_returns_clear_400_not_500(self):
        resp = self.client.patch(
            f"/api/restaurant/orders/{self.order.pk}/",
            {"status": RestaurantOrder.Status.PAID},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.treasury_transaction_id)

    def test_active_treasury_is_used_when_available(self):
        TreasuryAccount.objects.filter(company=self.company).update(is_active=True)
        resp = self.client.patch(
            f"/api/restaurant/orders/{self.order.pk}/",
            {"status": RestaurantOrder.Status.PAID},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.treasury_transaction_id)
