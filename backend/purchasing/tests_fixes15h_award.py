"""fixes15h: الترسية على عرض مُرسل سارٍ فقط — لا مسودة ولا مرفوض ولا منتهي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from partners.models import Supplier
from purchasing.models import (
    PurchaseOrder,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from purchasing.services import award_rfq
from purchasing.tests import make_company
from retail.models import Product


class AwardQuoteEligibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد 1")
        cls.rfq = SupplierRFQ.objects.create(
            company=cls.company,
            branch=cls.branch,
            number="RFQ-1",
            title="طلب اختبار",
            rfq_date=timezone.localdate(),
            status=SupplierRFQ.Status.QUOTED,
        )
        cls.rfq_line = SupplierRFQLine.objects.create(rfq=cls.rfq, product=cls.product, quantity=Decimal("10"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.rfq.refresh_from_db()
        self.rfq_line.refresh_from_db()
        self.supplier.refresh_from_db()

    def _quote(self, status, valid_until=None):
        quote = SupplierQuote.objects.create(
            rfq=self.rfq,
            supplier=self.supplier,
            status=status,
            delivery_days=3,
            valid_until=valid_until,
        )
        SupplierQuoteLine.objects.create(quote=quote, rfq_line=self.rfq_line, unit_price=Decimal("40"))
        return quote

    def _assert_refused(self, quote):
        with self.assertRaises(ValueError):
            award_rfq(self.rfq, quote_id=quote.pk, user=self.user)
        self.assertEqual(PurchaseOrder.objects.count(), 0)
        self.rfq.refresh_from_db()
        self.assertEqual(self.rfq.status, SupplierRFQ.Status.QUOTED)
        quote.refresh_from_db()
        self.assertNotEqual(quote.status, SupplierQuote.Status.AWARDED)

    def test_draft_quote_refused(self):
        self._assert_refused(self._quote(SupplierQuote.Status.DRAFT))

    def test_declined_quote_refused(self):
        self._assert_refused(self._quote(SupplierQuote.Status.DECLINED))

    def test_expired_sent_quote_refused(self):
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        self._assert_refused(self._quote(SupplierQuote.Status.SENT, valid_until=yesterday))

    def test_valid_sent_quote_awarded(self):
        # صالح حتى اليوم نفسه = ما زال ساريًا.
        quote = self._quote(SupplierQuote.Status.SENT, valid_until=timezone.localdate())
        order = award_rfq(self.rfq, quote_id=quote.pk, user=self.user)
        self.assertEqual(order.status, PurchaseOrder.Status.DRAFT)
        self.assertEqual(order.supplier_id, self.supplier.pk)
        self.assertEqual(order.total, Decimal("400.00"))
        quote.refresh_from_db()
        self.assertEqual(quote.status, SupplierQuote.Status.AWARDED)
        self.rfq.refresh_from_db()
        self.assertEqual(self.rfq.status, SupplierRFQ.Status.AWARDED)

    def test_sent_quote_without_validity_date_awarded(self):
        quote = self._quote(SupplierQuote.Status.SENT, valid_until=None)
        order = award_rfq(self.rfq, quote_id=quote.pk, user=self.user)
        self.assertEqual(order.total, Decimal("400.00"))
