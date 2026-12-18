"""فرز ١٦ ديسمبر — بند ٢/١٢: صلاحية التشغيلة تُحاكم بتاريخ المستند لا بتاريخ اليوم.

مستند مؤرخ قبل انتهاء التشغيلة يُقبل ولو أُدخل بعد انتهائها، ومستند مؤرخ
بعد الانتهاء يُرفض ولو أُدخل قبلها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from retail.tracking import consume_batch_fifo, validate_batch_for_sale

TODAY = datetime.date.today()


class BatchExpiryDocumentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تشغيلة",
            sku="BATCH-EXP-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="EXP-1",
            expiry_date=TODAY - datetime.timedelta(days=1),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        # طبقة تكلفة مربوطة بالتشغيلة نفسها حتى يجد الترحيل تكلفتها.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed-batch-exp-1",
            batch=self.batch,
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل تشغيلة", opening_balance=0)

    def test_validation_uses_the_document_date(self):
        # مستند بتاريخ قبل الانتهاء بعشرة أيام: مقبول.
        validate_batch_for_sale(
            self.batch,
            product=self.product,
            branch=self.branch,
            quantity=Decimal("1"),
            on_date=TODAY - datetime.timedelta(days=10),
        )
        # مستند بتاريخ بعد الانتهاء: مرفوض.
        with self.assertRaises(ValueError):
            validate_batch_for_sale(
                self.batch,
                product=self.product,
                branch=self.branch,
                quantity=Decimal("1"),
                on_date=TODAY + datetime.timedelta(days=5),
            )

    def _invoice(self, invoice_date):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=invoice_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            batch=self.batch,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_backdated_invoice_posts_and_future_dated_after_expiry_is_rejected(self):
        backdated = self._invoice(TODAY - datetime.timedelta(days=10))
        post_sales_invoice(backdated, created_by=self.user)
        backdated.refresh_from_db()
        self.assertEqual(backdated.status, SalesInvoice.Status.POSTED)

        future = self._invoice(TODAY + datetime.timedelta(days=5))
        with self.assertRaises(ValueError):
            post_sales_invoice(future, created_by=self.user)

    def test_expired_batch_leaves_stock_for_supplier_return_and_transfer(self):
        """مرتجع المورد/التحويل ليسا بيعًا: تشغيلة منتهية تُخرج من المخزن.

        كان consume_batch_fifo يستبعد المنتهي فيرفض رد بضاعة منتهية للمورد
        أو نقلها بين مخزنين — وهو مخرج مشروع لا بيع.
        """
        consumed = consume_batch_fifo(
            company=self.company, branch=self.branch, product=self.product, quantity=Decimal("4")
        )
        self.assertEqual(len(consumed), 1)
        self.assertEqual(consumed[0][0].pk, self.batch.pk)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("6"))
