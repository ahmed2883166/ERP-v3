"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 13:
حفظ عدّ/إرسال/إلغاء جلسة جرد بعد الاعتماد كان يكتب فوق حالة معتمدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product, StockCountSession, StockCountLine
from retail.services import cancel_count_session, save_counted_quantities, submit_count_session
from retail.tests import make_company


class StockCountStateGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="CNT-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.session = StockCountSession.objects.create(
            company=cls.company,
            branch=cls.branch,
            count_date=datetime.date.today(),
            status=StockCountSession.Status.APPROVED,
        )
        cls.line = StockCountLine.objects.create(
            session=cls.session,
            product=cls.product,
            system_quantity=Decimal("5"),
            counted_quantity=Decimal("5"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.line.refresh_from_db()
        self.session.refresh_from_db()

    def test_save_count_on_approved_session_rejected(self):
        with self.assertRaises(ValueError):
            save_counted_quantities(
                self.session, counts=[{"line_id": self.line.pk, "counted_quantity": "9"}], user=self.user
            )
        self.line.refresh_from_db()
        self.assertEqual(self.line.counted_quantity, Decimal("5"))

    def test_submit_approved_session_rejected(self):
        with self.assertRaises(ValueError):
            submit_count_session(self.session, created_by=self.user)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, StockCountSession.Status.APPROVED)

    def test_cancel_approved_session_rejected(self):
        with self.assertRaises(ValueError):
            cancel_count_session(self.session, created_by=self.user)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, StockCountSession.Status.APPROVED)
