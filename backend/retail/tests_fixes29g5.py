"""fixes29 G5: جرد منتج متتبع بالتشغيلة يلزم تحديد التشغيلة.

بند إجمالي (بلا تشغيلة) كان يحرّك المخزون العام وحده: عام 100
وتشغيلات 100، جرد 110 يصير عام 110 وتشغيلات 100 — لا صرف فوق 100.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, Stock, StockCountLine, StockCountSession
from retail.services import (
    approve_count_session,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from retail.tracking import receive_batch


class BatchCountRequiresBatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = User.objects.create_user(
            username="approver29", password="x", company=cls.company, branch=cls.branch
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تشغيلة جرد",
            sku="BATCH-CNT-29",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("10"),
        )
        cls.batch = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="LOT-100",
            expiry_date=None,
            quantity=Decimal("100"),
            unit_cost=Decimal("10"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    def _session(self, number):
        return StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            count_date=datetime.date.today(),
            created_by=self.user,
        )

    def _general(self):
        return Stock.objects.filter(company=self.company, branch=self.branch, product=self.product).aggregate(
            total=Sum("quantity")
        )["total"]

    def test_plain_line_start_refused_stock_unchanged(self):
        session = self._session("CNT-PLAIN")
        StockCountLine.objects.create(session=session, product=self.product)
        with self.assertRaises(ValueError):
            start_count_session(session)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.DRAFT)
        self.assertEqual(self._general(), Decimal("100"))
        self.assertEqual(ProductBatch.objects.get(pk=self.batch.pk).quantity, Decimal("100"))

    def test_create_session_api_plain_batch_product_refused(self):
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": str(datetime.date.today()),
                "products": [{"product": self.product.pk, "batch": None}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(StockCountSession.objects.count(), 0)

    def test_add_line_api_plain_batch_product_refused(self):
        session = self._session("CNT-ADD")
        resp = self.client.post(
            f"/api/retail/stock-counts/{session.pk}/lines/",
            {"product": self.product.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(session.lines.count(), 0)

    def test_batch_line_count_110_updates_general_and_batch(self):
        session = self._session("CNT-BATCH")
        line = StockCountLine.objects.create(session=session, product=self.product, batch=self.batch)
        start_count_session(session)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "110"}])
        submit_count_session(session)
        approve_count_session(session, created_by=self.approver)
        self.assertEqual(self._general(), Decimal("110"))
        self.assertEqual(ProductBatch.objects.get(pk=self.batch.pk).quantity, Decimal("110"))
