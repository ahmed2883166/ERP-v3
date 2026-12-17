"""بند 5 (تكملة) — رسالة واضحة حين لا توجد تشغيلات متاحة للصنف المتتبع.

قبل التعديل كانت نقطة البيع تقول «اختر التشغيلة قبل البيع» حتى لو لم
يكن للصنف أي تشغيلة متاحة في الفرع، فيقف الكاشير أمام قائمة فارغة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import PosSession, Product, ProductBatch
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosTrackedNoBatchesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
            branch=cls.branch,
        )
        cls.batch_product = Product.objects.create(
            company=cls.company,
            name="متتبع بلا تشغيلات",
            sku="POS-B0",
            tracking_mode="BATCH",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        PosSession.objects.create(
            company=cls.company,
            branch=cls.branch,
            treasury_account=cls.cash,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.batch_product.refresh_from_db()

    def _sale(self, items):
        return self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": self.cash.pk,
                "items": items,
            },
            format="json",
        )

    def test_no_batches_available_gives_clear_message(self):
        response = self._sale([{"product": self.batch_product.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400, response.content)
        detail = str(response.data)
        self.assertIn("لا توجد تشغيلات متاحة", detail)

    def test_zero_quantity_batch_counts_as_unavailable(self):
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="B-EMPTY",
            quantity=Decimal("0"),
            unit_cost=Decimal("10"),
        )
        response = self._sale([{"product": self.batch_product.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("لا توجد تشغيلات متاحة", str(response.data))

    def test_available_batch_keeps_choose_batch_message(self):
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="B-1",
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
        )
        response = self._sale([{"product": self.batch_product.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("اختر التشغيلة", str(response.data))
        self.assertNotIn("لا توجد تشغيلات متاحة", str(response.data))
