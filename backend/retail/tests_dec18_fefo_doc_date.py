"""بند L-041 (الجزء الأول) — انتهاء التشغيلة بتاريخ المستند لا بتاريخ اليوم.

صرف من تشغيلة انتهت أمس لكن بتاريخ مستند قبل الانتهاء كان يُرفض ظلمًا،
ومستند مؤرخ بعد الانتهاء يُرفض ولو أُدخل قبل انتهائها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product
from retail.tests import make_company
from retail.tracking import consume_batch_fifo, receive_batch


class BatchExpiryDocumentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="دواء",
            sku="FEFO-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.expiry = datetime.date(2026, 6, 1)
        self.batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="EXP-1",
            expiry_date=self.expiry,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
        )

    def test_document_before_expiry_may_consume(self):
        consumed = consume_batch_fifo(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            skip_expired=True,
            on_date=datetime.date(2026, 5, 20),
        )
        self.assertEqual(consumed[0][0].pk, self.batch.pk)
        self.assertEqual(consumed[0][1], Decimal("2"))

    def test_document_after_expiry_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "غير كافٍ"):
            consume_batch_fifo(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("2"),
                skip_expired=True,
                on_date=datetime.date(2026, 6, 10),
            )
