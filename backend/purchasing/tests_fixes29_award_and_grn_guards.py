"""fixes29: الترسية على RFQ تحت قفل، وعكس إذن الاستلام بفحص كفاية.

الترسية كانت تقرأ حالة الطلب من الكائن الممرَّر بلا قفل، فترسيتان
متزامنتان (أو استدعاء بكائن قديم) تنشئان أمرَي شراء لنفس الطلب.
وعكس إذن الاستلام كان ينقص received_quantity بلا التأكد أن المسجل يكفي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from partners.models import Supplier
from purchasing.models import (
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from purchasing.services import award_rfq, post_goods_receipt, reverse_goods_receipt
from purchasing.tests import make_company
from retail.models import Product


class AwardRfqLockTests(TestCase):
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
            number="RFQ-LOCK",
            title="طلب اختبار",
            rfq_date=timezone.localdate(),
            status=SupplierRFQ.Status.QUOTED,
        )
        cls.rfq_line = SupplierRFQLine.objects.create(rfq=cls.rfq, product=cls.product, quantity=Decimal("10"))
        cls.quote = SupplierQuote.objects.create(
            rfq=cls.rfq,
            supplier=cls.supplier,
            status=SupplierQuote.Status.SENT,
            delivery_days=3,
        )
        SupplierQuoteLine.objects.create(quote=cls.quote, rfq_line=cls.rfq_line, unit_price=Decimal("40"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.rfq.refresh_from_db()
        self.rfq_line.refresh_from_db()

    def test_award_with_stale_rfq_object_is_refused(self):
        # كائن قُرئ قبل الترسية (حالته QUOTED) — يمثّل طلبًا متزامنًا
        # كان يرى الحالة القديمة ويمرّ بلا قفل. الترسية الأولى تتم على
        # نسخة أخرى حتى يبقى هذا الكائن قديمًا فعلًا.
        stale = SupplierRFQ.objects.get(pk=self.rfq.pk)
        award_rfq(SupplierRFQ.objects.get(pk=self.rfq.pk), quote_id=self.quote.pk, user=self.user)
        self.assertEqual(PurchaseOrder.objects.count(), 1)

        # عرض وصل متأخرًا (SENT) على طلب مُرسّى: بلا قفل تمرّ الترسية
        # الثانية لأن كائن الـrfq القديم ما زال يقول QUOTED.
        late_quote = SupplierQuote.objects.create(
            rfq=self.rfq,
            supplier=Supplier.objects.create(company=self.company, name="مورد 2"),
            status=SupplierQuote.Status.SENT,
            delivery_days=5,
        )
        SupplierQuoteLine.objects.create(quote=late_quote, rfq_line=self.rfq_line, unit_price=Decimal("45"))

        with self.assertRaises(ValueError):
            award_rfq(stale, quote_id=late_quote.pk, user=self.user)

        self.assertEqual(PurchaseOrder.objects.count(), 1)
        self.rfq.refresh_from_db()
        self.assertEqual(self.rfq.status, SupplierRFQ.Status.AWARDED)


class GoodsReceiptReversalQuantityGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = Supplier.objects.create(company=self.company, name="مورد 2")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.today = datetime.date.today()
        self.order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-GRN-GUARD",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        self.pol = PurchaseOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        self.grn = self.order.goods_receipts.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="GRN-GUARD",
            receipt_date=self.today,
            received_by_name="أمين المخزن",
        )
        self.grl = GoodsReceiptLine.objects.create(
            goods_receipt=self.grn,
            purchase_order_line=self.pol,
            product=self.product,
            received_quantity=Decimal("4"),
            unit_cost=Decimal("50"),
        )
        post_goods_receipt(self.grn, user=self.user)

    def test_reversal_decrements_received_quantity_once(self):
        self.pol.refresh_from_db()
        self.assertEqual(self.pol.received_quantity, Decimal("4"))
        reverse_goods_receipt(self.grn, user=self.user)
        self.pol.refresh_from_db()
        self.assertEqual(self.pol.received_quantity, Decimal("0"))

    def test_reversal_refused_when_received_quantity_short(self):
        # استلام مُعدَّل/عكس سابق أزال الكمية المسجلة على بند الأمر.
        PurchaseOrderLine.objects.filter(pk=self.pol.pk).update(received_quantity=Decimal("0"))
        with self.assertRaises(ValueError):
            reverse_goods_receipt(self.grn, user=self.user)
        self.grn.refresh_from_db()
        self.pol.refresh_from_db()
        self.assertEqual(self.grn.status, self.grn.Status.POSTED)
        self.assertEqual(self.pol.received_quantity, Decimal("0"))
