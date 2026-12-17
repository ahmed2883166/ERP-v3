"""الأصناف المتتبعة بالسيريال: كمية كسرية مرفوضة في كل مسارات المخزون.

المراجعة: الكمية 1.500 كانت تمرّ لأن الكود يحوّل الكمية بـ int()
فيقارن سيريالًا واحدًا بـ1، فيخرج 1.5 وحدة من المخزون وسجل السيريالات
فيه واحد. القاعدة: كمية صنف السيريال عدد صحيح دائمًا، وأي كسر يُرفض
برسالة عربية واضحة قبل أي حركة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import consume_stock, receive_stock, transfer_stock
from retail.models import InvoiceLineSerial, Product, ProductSerial, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import post_sales_invoice
from retail.tests import make_company
from retail.tracking import create_serials
from warehouses.models import Warehouse


class SerialQuantityGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="SQ1", name="مخزن", is_default=True
        )
        cls.other = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="SQ2", name="ثانٍ")
        cls.product = Product.objects.create(
            company=cls.company,
            name="جهاز",
            sku="SQ-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="seed-sq-1",
            warehouse=cls.warehouse,
        )
        create_serials(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            serial_numbers=["SQ-A", "SQ-B"],
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other.refresh_from_db()
        self.product.refresh_from_db()
        self.warehouse.refresh_from_db()

    def test_fractional_issue_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "عدد صحيح"):
            consume_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("1.5"),
                warehouse=self.warehouse,
            )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.warehouse, product=self.product).quantity,
            Decimal("2"),
        )

    def test_fractional_receipt_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "عدد صحيح"):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("1.500"),
                unit_cost=Decimal("100"),
                warehouse=self.warehouse,
            )

    def test_fractional_transfer_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "عدد صحيح"):
            transfer_stock(
                company=self.company,
                from_branch=self.branch,
                to_branch=self.branch,
                product=self.product,
                quantity=Decimal("1.5"),
                from_warehouse=self.warehouse,
                to_warehouse=self.other,
            )

    def test_whole_quantity_is_accepted(self):
        total = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            warehouse=self.warehouse,
        )
        self.assertEqual(total, Decimal("100.00"))

    def test_invoice_with_fractional_serial_quantity_is_rejected(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-SQ-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1.5"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        InvoiceLineSerial.objects.create(invoice_line=line, serial=ProductSerial.objects.get(serial_number="SQ-A"))
        with self.assertRaisesMessage(ValueError, "عدد صحيح"):
            post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertNotEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_invoice_with_whole_serial_quantity_posts(self):
        customer = create_customer_with_opening(company=self.company, name="عميل ٢", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-SQ-2",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        InvoiceLineSerial.objects.create(invoice_line=line, serial=ProductSerial.objects.get(serial_number="SQ-A"))
        posted = post_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(posted.status, SalesInvoice.Status.POSTED)


class RestoreLayersIntoNamedWarehouseTests(TestCase):
    """restore_stock_layers(warehouse=...) يستلم في المخزن المستلم لا مخزن الصرف."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.source = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RW1", name="مخزن الصرف", is_default=True
        )
        cls.target = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="RW2", name="المستلم")
        cls.product = Product.objects.create(
            company=cls.company,
            name="خامة",
            sku="RW-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("15"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="seed-rw-1",
            warehouse=cls.source,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.source.refresh_from_db()
        self.target.refresh_from_db()

    def test_restore_goes_to_named_warehouse(self):
        from retail.costing import consume_stock_detail, restore_stock_layers

        total, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            warehouse=self.source,
        )
        self.assertEqual(total, Decimal("40.00"))
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            breakdown=breakdown,
            kind="SALES_RETURN",
            source_type="material_issue_return",
            source_id="MIR-1",
            created_by=self.user,
            warehouse=self.target,
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.target, product=self.product).quantity, Decimal("4")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.source, product=self.product).quantity, Decimal("6")
        )
