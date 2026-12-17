"""fixes14: سيريال/تشغيلة مرتجع المبيعات مربوطة ببند الفاتورة الأصلي.

سيريال بيع في فاتورة A لا يُردّ على فاتورة B، والتشغيلة المحددة
يدويًا لا تُزاد إن لم تخص المنتج/الفرع/الشركة/بند الفاتورة الأصلي —
والرفض بلا أي تغيير رصيد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    InvoiceLineSerial,
    Product,
    ProductBatch,
    ProductSerial,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
)
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company


class ReturnTrackingOwnershipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع آخر")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.serial_product = Product.objects.create(
            company=cls.company,
            name="جهاز",
            sku="SER-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        cls.batch_product = Product.objects.create(
            company=cls.company,
            name="دواء",
            sku="BAT-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        for product in (cls.serial_product, cls.batch_product):
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("50"),
                source_type="test",
                source_id=f"seed-{product.sku}",
            )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.batch_product.refresh_from_db()
        self.customer.refresh_from_db()
        self.other_branch.refresh_from_db()
        self.serial_product.refresh_from_db()

    def _serial_invoice(self, number, serial_number):
        serial = ProductSerial.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.serial_product,
            serial_number=serial_number,
            status=ProductSerial.Status.AVAILABLE,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.serial_product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)
        return post_sales_invoice(invoice, created_by=self.user)

    def _return(self, number, invoice, product, **line_kwargs):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=number,
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
            **line_kwargs,
        )
        return ret

    def _stock_qty(self, product):
        return Stock.objects.get(branch=self.branch, product=product).quantity

    def test_serial_from_other_invoice_refused_no_balance_change(self):
        invoice_a = self._serial_invoice("INV-A", "S-A")
        invoice_b = self._serial_invoice("INV-B", "S-B")
        self.assertEqual(self._stock_qty(self.serial_product), Decimal("8"))
        ret = self._return("SR-X", invoice_b, self.serial_product, serial_numbers=["S-A"])
        with self.assertRaisesMessage(ValueError, "لم يُبع في بند الفاتورة الأصلي"):
            post_sales_return(ret, created_by=self.user)
        # لا رصيد تغيّر: المخزون والسيريالان وحالة المرتجع كما هي.
        self.assertEqual(self._stock_qty(self.serial_product), Decimal("8"))
        self.assertEqual(ProductSerial.objects.get(serial_number="S-A").status, ProductSerial.Status.SOLD)
        self.assertEqual(ProductSerial.objects.get(serial_number="S-B").status, ProductSerial.Status.SOLD)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)
        # والسيريال الصحيح لفاتورة B يُقبل ويعود متاحًا.
        ret2 = self._return("SR-OK", invoice_b, self.serial_product, serial_numbers=["S-B"])
        post_sales_return(ret2, created_by=self.user)
        self.assertEqual(ProductSerial.objects.get(serial_number="S-B").status, ProductSerial.Status.AVAILABLE)
        self.assertEqual(self._stock_qty(self.serial_product), Decimal("9"))
        self.assertIsNotNone(invoice_a.pk)

    def test_serial_wrong_branch_refused(self):
        invoice = self._serial_invoice("INV-C", "S-C")
        # السيريال انتقل لفرع آخر بعد البيع — لا يُردّ على فرع المرتجع.
        ProductSerial.objects.filter(serial_number="S-C").update(branch=self.other_branch)
        ret = self._return("SR-BR", invoice, self.serial_product, serial_numbers=["S-C"])
        with self.assertRaisesMessage(ValueError, "ليس في فرع المرتجع"):
            post_sales_return(ret, created_by=self.user)
        self.assertEqual(self._stock_qty(self.serial_product), Decimal("9"))
        self.assertEqual(ProductSerial.objects.get(serial_number="S-C").status, ProductSerial.Status.SOLD)

    def _batch_invoice(self, number, batch):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.batch_product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
            batch=batch,
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def test_foreign_batch_refused_no_balance_change(self):
        own_batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="LOT-1",
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
        )
        other_batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="LOT-2",
            quantity=Decimal("7"),
            unit_cost=Decimal("50"),
        )
        wrong_branch_batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.other_branch,
            product=self.batch_product,
            batch_number="LOT-3",
            quantity=Decimal("7"),
            unit_cost=Decimal("50"),
        )
        invoice = self._batch_invoice("INV-LOT", own_batch)
        own_batch.refresh_from_db()
        self.assertEqual(own_batch.quantity, Decimal("3"))  # بيع 2
        stock_before = self._stock_qty(self.batch_product)

        # تشغيلة أخرى لنفس المنتج والفرع لكن ليست تشغيلة البند الأصلي.
        ret = self._return("SR-LOT-X", invoice, self.batch_product, batch=other_batch)
        with self.assertRaisesMessage(ValueError, "ليست تشغيلة بند الفاتورة الأصلي"):
            post_sales_return(ret, created_by=self.user)
        # تشغيلة فرع آخر.
        ret2 = self._return("SR-LOT-BR", invoice, self.batch_product, batch=wrong_branch_batch)
        with self.assertRaisesMessage(ValueError, "ليست في فرع المرتجع"):
            post_sales_return(ret2, created_by=self.user)

        for batch, qty in ((own_batch, "3"), (other_batch, "7"), (wrong_branch_batch, "7")):
            batch.refresh_from_db()
            self.assertEqual(batch.quantity, Decimal(qty))
        self.assertEqual(self._stock_qty(self.batch_product), stock_before)

        # التشغيلة الصحيحة تُقبل وتُزاد.
        ret3 = self._return("SR-LOT-OK", invoice, self.batch_product, batch=own_batch)
        post_sales_return(ret3, created_by=self.user)
        own_batch.refresh_from_db()
        self.assertEqual(own_batch.quantity, Decimal("4"))
