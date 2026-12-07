"""fixes14: ترحيل مرتجع الشراء ذري بالكامل — فشل بند لاحق يرجع
أثر البنود السابقة (مخزون/تشغيلة/سيريال/قيد/حالة) كله."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_return
from purchasing.tests import make_company
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, ProductSerial, Stock


class PurchaseReturnAtomicTests(TestCase):
    def test_later_line_failure_rolls_back_earlier_effects(self):
        company, branch, user = make_company()
        supplier = create_supplier_with_opening(company=company, name="مورّد", opening_balance=0)
        batch_product = Product.objects.create(
            company=company,
            name="دواء",
            sku="PR-BAT",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        serial_product = Product.objects.create(
            company=company,
            name="جهاز",
            sku="PR-SER",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        for product in (batch_product, serial_product):
            receive_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=Decimal("5"),
                unit_cost=Decimal("50"),
                source_type="test",
                source_id=f"seed-{product.sku}",
            )
        batch = ProductBatch.objects.create(
            company=company,
            branch=branch,
            product=batch_product,
            batch_number="LOT-PR",
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
        )
        serial = ProductSerial.objects.create(
            company=company,
            branch=branch,
            product=serial_product,
            serial_number="S-PR-1",
            status=ProductSerial.Status.AVAILABLE,
        )
        pr = PurchaseReturn.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            number="PR-ATOMIC",
            return_date=datetime.date.today(),
        )
        batch_line = PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=batch_product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
            batch=batch,
        )
        # بند لاحق فاشل: سيريالات ناقصة — يفشل بعد خصم مخزون
        # وتشغيلة البند الأول إن لم يكن الترحيل ذريًا.
        serial_line = PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=serial_product,
            quantity=Decimal("1"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
            serial_numbers=[],
        )
        journals_before = JournalEntry.objects.filter(company=company).count()
        with self.assertRaisesMessage(ValueError, "عدد السيريالات"):
            post_purchase_return(pr, user=user)

        batch.refresh_from_db()
        serial.refresh_from_db()
        pr.refresh_from_db()
        batch_line.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("5"))
        self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)
        self.assertEqual(Stock.objects.get(branch=branch, product=batch_product).quantity, Decimal("5"))
        self.assertEqual(Stock.objects.get(branch=branch, product=serial_product).quantity, Decimal("5"))
        self.assertEqual(batch_line.removed_cost, Decimal("0"))
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertIsNone(pr.journal_entry_id)
        self.assertEqual(JournalEntry.objects.filter(company=company).count(), journals_before)

        # بعد تصحيح البند الفاشل يرحّل المرتجع كاملًا مرة واحدة.
        serial_line.serial_numbers = ["S-PR-1"]
        serial_line.save(update_fields=["serial_numbers"])
        post_purchase_return(pr, user=user)
        batch.refresh_from_db()
        serial.refresh_from_db()
        pr.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("3"))
        self.assertEqual(serial.status, ProductSerial.Status.RETURNED)
        self.assertEqual(pr.status, PurchaseReturn.Status.POSTED)
        self.assertIsNotNone(pr.journal_entry_id)
