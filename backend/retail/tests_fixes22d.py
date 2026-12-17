"""fixes22 D — قفل الصف قبل فحص الحالة (بنود 1-3).

كل اختبار يمرر كائنًا قديم الحالة (كما يراه طلب متزامن ثانٍ قبل
القفل): بلا قفل وإعادة قراءة يمر الترحيل الثاني، ومعهما يُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    DeliveryNote,
    DeliveryNoteLine,
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    Stock,
    StockMovement,
)
from retail.services import post_delivery_note, post_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer


class RowLockBeforeStatusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="LOCK-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="LOCK-OPEN",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def test_stale_sales_invoice_cannot_post_twice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-LOCK-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        stale = SalesInvoice.objects.get(pk=invoice.pk)  # APPROVED كما قبل الترحيل الأول
        post_sales_invoice(invoice, created_by=self.user)
        with self.assertRaises(ValueError):
            post_sales_invoice(stale, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("18"))
        self.assertEqual(
            JournalEntry.objects.filter(
                company=self.company, source_type="sales_invoice", source_id=str(invoice.pk)
            ).count(),
            1,
        )

    def test_stale_delivery_note_and_order_line_cannot_overdeliver(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-LOCK-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        order_line = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )

        def make_note(number, qty):
            note = DeliveryNote.objects.create(
                company=self.company,
                branch=self.branch,
                sales_order=order,
                number=number,
                delivery_date=self.today,
            )
            DeliveryNoteLine.objects.create(
                delivery_note=note, order_line=order_line, product=self.product, quantity=Decimal(qty)
            )
            return note

        note1 = make_note("DN-LOCK-1", "10")
        note2 = make_note("DN-LOCK-2", "10")
        stale_note1 = DeliveryNote.objects.get(pk=note1.pk)  # DRAFT قديمة
        post_delivery_note(note1, created_by=self.user)
        # نفس الإذن بكائن قديم: يُرفض بالحالة المقفلة.
        with self.assertRaises(ValueError):
            post_delivery_note(stale_note1, created_by=self.user)
        # إذن ثانٍ على بند أمر مُسلَّم بالكامل: يُرفض بالمتبقي صفر.
        with self.assertRaises(ValueError):
            post_delivery_note(note2, created_by=self.user)
        order_line.refresh_from_db()
        self.assertEqual(order_line.delivered_quantity, Decimal("10"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="delivery_note").count(),
            1,
        )

    def test_stale_warehouse_transfer_cannot_move_twice(self):
        wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="LA", name="مخزن أ", is_default=True
        )
        wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="LB", name="مخزن ب")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="LOCK-WH",
            warehouse=wh_a,
        )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=wh_a,
            to_warehouse=wh_b,
            number="WT-LOCK-1",
            transfer_date=self.today,
        )
        transfer.lines.create(product=self.product, quantity=Decimal("4"))
        stale = WarehouseTransfer.objects.get(pk=transfer.pk)  # DRAFT قديمة
        post_warehouse_transfer(transfer, created_by=self.user)
        with self.assertRaises(ValueError):
            post_warehouse_transfer(stale, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=wh_b, product=self.product).quantity, Decimal("4")
        )
        self.assertEqual(
            StockMovement.objects.filter(source_type="warehouse_transfer", source_id=transfer.number).count(), 2
        )
