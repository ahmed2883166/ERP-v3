"""ذرّية الرصيد الافتتاحي: فشل القيد بعد إضافة المخزون لا يترك أثرًا.

الاختبار القديم `test_invalid_inputs_rejected_atomically` يختبر مدخلات
مرفوضة قبل بدء أي تغيير، فهو لا يثبت التراجع عند فشل خطوة متأخرة.
هنا يفشل `post_journal` بعد إنشاء السجل وإضافة المخزون والطبقة
والتشغيلة: الواجب ألا يبقى أي أثر — لا سجل افتتاحي، ولا رصيد، ولا
طبقة، ولا حركة، ولا تشغيلة، ولا قيد.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from accounting.models import JournalEntry

from .models import OpeningStock, Product, ProductBatch, Stock, StockCostLayer, StockMovement
from .services import create_opening_stock
from .tests import make_company


class OpeningStockAtomicityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.plain = Product.objects.create(
            company=cls.company,
            name="صنف عادي",
            sku="AT-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            tax_rate=Decimal("0"),
        )
        cls.tracked = Product.objects.create(
            company=cls.company,
            name="صنف بتشغيلة",
            sku="AT-2",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _create(self, product, **extra):
        return create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            opening_date=self.today,
            created_by=self.user,
            **extra,
        )

    def _assert_no_trace(self, product):
        self.assertFalse(OpeningStock.objects.filter(company=self.company, product=product).exists())
        self.assertFalse(Stock.objects.filter(company=self.company, product=product).exists())
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, product=product).exists())
        self.assertFalse(StockMovement.objects.filter(company=self.company, product=product).exists())
        self.assertFalse(ProductBatch.objects.filter(company=self.company, product=product).exists())
        self.assertFalse(
            JournalEntry.objects.filter(company=self.company, source_type="opening_stock").exists(),
        )

    def test_journal_failure_after_stock_leaves_no_trace(self):
        """فشل القيد بعد نجاح المخزون: كل شيء يتراجع."""
        with mock.patch("retail.services.post_journal", side_effect=RuntimeError("قيد مرفوض")):
            with self.assertRaises(RuntimeError):
                self._create(self.plain)
        self._assert_no_trace(self.plain)

    def test_journal_failure_after_batch_stock_leaves_no_trace(self):
        """نفس الفشل المتأخر لصنف متتبع: لا تشغيلة ولا رصيد تشغيلة."""
        with mock.patch("retail.services.post_journal", side_effect=RuntimeError("قيد مرفوض")):
            with self.assertRaises(RuntimeError):
                self._create(self.tracked, batch_number="LOT-AT")
        self._assert_no_trace(self.tracked)

    def test_success_still_posts_everything(self):
        """المسار السليم بعد التعديل: السجل والرصيد والطبقة والقيد معًا."""
        entry = self._create(self.tracked, batch_number="LOT-OK")
        entry.refresh_from_db()
        self.assertEqual(entry.value, Decimal("500.00"))
        self.assertIsNotNone(entry.journal_entry_id)
        self.assertEqual(Stock.objects.get(company=self.company, product=self.tracked).quantity, Decimal("10"))
        self.assertEqual(ProductBatch.objects.get(company=self.company, product=self.tracked).quantity, Decimal("10"))
        self.assertEqual(StockCostLayer.objects.get(company=self.company, product=self.tracked).quantity, Decimal("10"))
