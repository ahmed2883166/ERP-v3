"""سياسة عكس فاتورة بيع لها مرتجعات: بلا مرتجع مسموح، مرتجع مسودة لا
يمنع العكس (L-038 — مسودة بلا أثر)، مرحّل مرفوض مباشرةً وله مسار مرتبط
يصفّر 1200/1210/5000 و1100."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import (
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice,
    reverse_sales_invoice_and_returns,
)
from retail.tests import make_company
from partners.services import create_customer_with_opening


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class SalesReversalReturnsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="REV-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="rev-1",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _invoice(self, qty="10"):
        from retail.models import SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{qty}",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _return(self, invoice, qty="2"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=f"SR-{qty}-{invoice.pk}",
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_posted_return_with_delivered_part_linked_reversal_reconciles(self):
        """مرتجع معتمد + جزء مسلّم: شراء 10 @ 50 (1200 = 500)، تسليم 6،
        فاتورة 10، مرتجع 2، ثم العكس المرتبط — 1200 = مخزون 4 × 50،
        و1210 = مسلّم 6 × 50، و5000 ورصيد العميل صفر."""
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
        from purchasing.services import post_purchase_invoice
        from retail.models import DeliveryNote, DeliveryNoteLine, SalesOrder, SalesOrderLine
        from retail.services import post_delivery_note

        # مخزون بقيد شراء حقيقي بدل receive_stock (بلا قيد) حتى تكون
        # مطابقة 1200/1210 ذات معنى.
        Stock.objects.filter(branch=self.branch, product=self.product).delete()
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        pinv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-DEL-1",
            invoice_date=datetime.date.today(),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=pinv, product=self.product, quantity=Decimal("10"), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(pinv, user=self.user)
        self.assertEqual(gl(self.company, "1200"), Decimal("500"))

        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-DEL-1",
            order_date=datetime.date.today(),
            status=SalesOrder.Status.CONFIRMED,
        )
        order_line = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        note = DeliveryNote.objects.create(
            company=self.company,
            branch=self.branch,
            sales_order=order,
            number="DN-DEL-1",
            delivery_date=datetime.date.today(),
        )
        DeliveryNoteLine.objects.create(
            delivery_note=note, order_line=order_line, product=self.product, quantity=Decimal("6")
        )
        post_delivery_note(note, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("4"))
        self.assertEqual(gl(self.company, "1210"), Decimal("300"))  # 6 × 50 مسلّمة
        self.assertEqual(gl(self.company, "1200"), Decimal("200"))  # 4 × 50 باقية

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_order=order,
            number="INV-DEL-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(gl(self.company, "1210"), Decimal("0"))  # الجزء المسلّم فُوتر
        self.assertEqual(gl(self.company, "1200"), Decimal("0"))
        self.assertEqual(gl(self.company, "5000"), Decimal("500"))  # تكلفة 10 × 50

        ret = self._return(invoice, qty="2")
        post_sales_return(ret, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_sales_invoice(invoice, created_by=self.user)
        reverse_sales_invoice_and_returns(invoice, created_by=self.user, reason="عكس مرتبط في اختبار")
        # المخزون 4 (المسلّم 6 ما زال خارجًا في 1210) والتكلفة صفر.
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("4"))
        self.assertEqual(gl(self.company, "1200"), Decimal("200"))
        self.assertEqual(gl(self.company, "1210"), Decimal("300"))
        self.assertEqual(gl(self.company, "5000"), Decimal("0"))
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4000"), Decimal("0"))

    def test_no_returns_reversal_allowed(self):
        invoice = self._invoice()
        reverse_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        for code in ("1100", "1200", "4000", "5000"):
            self.assertEqual(gl(self.company, code), Decimal("0"))

    def test_draft_return_does_not_block_reversal(self):
        """L-038: المسودة بلا قيد ولا حركة مخزون فلا تحجز الفاتورة."""
        invoice = self._invoice()
        draft = self._return(invoice)
        reverse_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(draft.status, SalesReturn.Status.DRAFT)

    def test_posted_return_refused_direct_linked_path_reconciles(self):
        invoice = self._invoice()
        ret = self._return(invoice)
        post_sales_return(ret, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_sales_invoice(invoice, created_by=self.user)
        reverse_sales_invoice_and_returns(invoice, created_by=self.user, reason="عكس مرتبط في اختبار")
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        for code in ("1100", "1200", "4000", "5000"):
            self.assertEqual(gl(self.company, code), Decimal("0"), code)
