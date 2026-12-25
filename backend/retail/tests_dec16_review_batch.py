"""تقرير المراجعة الشامل (١٦/١٢/٢٠٢٦) — البنود ٣-٥ في المبيعات والمخزون.

٣) مرتجع بيع ببنود غير مرتبطة ببند فاتورة كان يتكرر فوق المباع: السقف
   يقارن بمباع الفاتورة ولا يطرح المرتجعات المرحّلة السابقة غير المرتبطة.
٤) بيع تشغيلة محددة كان يُكلَّف من أقدم طبقة FIFO لا من طبقة التشغيلة.
٥) عكس فاتورة بيع عليها مرتجع مرتبط ببندها فقط (بلا ربط رأس) كان ينجح
   ويقلب 1100 دائنًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import effective_journal_lines
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    DeliveryNote,
    DeliveryNoteLine,
    Product,
    ProductBatch,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockCostLayer,
)
from retail.services import (
    post_delivery_note,
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice,
    reverse_sales_invoice_and_returns,
)
from retail.tests import make_company


class _RetailBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()

    def _gl(self, code):
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _product(self, sku, *, method="AVG", tracking=None, purchase="50"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal(purchase),
            sale_price=Decimal("100"),
            cost_method=method,
            tax_rate=Decimal("0"),
            tracking_mode=tracking or Product.TrackingMode.NONE,
        )

    def _receive(self, product, qty, cost, batch=None):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"{product.sku}-{qty}-{cost}",
            batch=batch,
        )

    def _sell(self, product, qty, price, *, batch=None, number="SI-RB-1"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(str(qty)),
            unit_price=Decimal(str(price)),
            tax_rate=Decimal("0"),
            batch=batch,
        )
        return post_sales_invoice(invoice, created_by=self.user), line


class UnlinkedReturnCapTests(_RetailBase):
    """البند ٣: المرتجعات السابقة غير المرتبطة تُطرح من سقف المباع."""

    def _return(self, invoice, *, qty="2", price="0", link_line=False):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=invoice.lines.get().product,
            invoice_line=invoice.lines.get() if link_line else None,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
            # تكلفة صريحة: المرتجع غير المرتبط بسطر فاتورة لم يعد يخمّن
            # التكلفة الحالية — وهذا التست يختبر سقف الكمية لا التكلفة.
            unit_cost=Decimal("50"),
        )
        return ret

    def test_second_unlinked_return_above_sold_quantity_is_refused(self):
        product = self._product("CAP-1")
        self._receive(product, 10, 50)
        before_1200 = self._gl("1200")
        invoice, _line = self._sell(product, 2, 100)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("8"))
        self.assertEqual(self._gl("1100"), Decimal("200"))

        post_sales_return(self._return(invoice), created_by=self.user, branch=self.branch)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("10"))
        after_first_1200 = self._gl("1200")

        second = self._return(invoice)
        with self.assertRaisesMessage(ValueError, "تتجاوز الكمية المباعة"):
            post_sales_return(second, created_by=self.user, branch=self.branch)
        second.refresh_from_db()
        self.assertEqual(second.status, SalesReturn.Status.DRAFT)
        # لا مخزون زائد ولا 1200 زائد.
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("10"))
        self.assertEqual(self._gl("1200"), after_first_1200)
        self.assertEqual(after_first_1200, before_1200)

    def test_unlinked_return_counts_against_linked_returns_of_same_product(self):
        """مرتجع مرتبط بند + مرتجع غير مرتبط لنفس المنتج: مجموعهما ≤ المباع."""
        product = self._product("CAP-2")
        self._receive(product, 10, 50)
        invoice, _line = self._sell(product, 2, 100, number="SI-RB-2")
        post_sales_return(
            self._return(invoice, qty="1", price="100", link_line=True), created_by=self.user, branch=self.branch
        )
        with self.assertRaisesMessage(ValueError, "تتجاوز الكمية المباعة"):
            post_sales_return(self._return(invoice, qty="2"), created_by=self.user, branch=self.branch)


class BatchSaleCostTests(_RetailBase):
    """البند ٤: بيع تشغيلة يُكلَّف من طبقة التشغيلة نفسها."""

    def setUp(self):
        super().setUp()
        self.product = self._product("BAT-C", method="FIFO", tracking=Product.TrackingMode.BATCH, purchase="100")
        self.batch_a = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="LOT-A",
            quantity=Decimal("10"),
        )
        self.batch_b = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="LOT-B",
            quantity=Decimal("10"),
        )
        self._receive(self.product, 10, 100, batch=self.batch_a)
        self._receive(self.product, 10, 200, batch=self.batch_b)

    def _layer_qty(self, batch=None):
        qs = StockCostLayer.objects.filter(
            company=self.company, branch=self.branch, product=self.product, quantity__gt=0
        )
        if batch is not None:
            qs = qs.filter(batch=batch)
        return sum((layer.quantity for layer in qs), Decimal("0"))

    def test_invoice_sale_from_batch_uses_batch_layer_cost(self):
        before_1200 = self._gl("1200")
        invoice, line = self._sell(self.product, 10, 300, batch=self.batch_b)
        line.refresh_from_db()
        self.assertEqual(line.cogs_amount, Decimal("2000"))
        self.assertEqual(self._gl("1200") - before_1200, Decimal("-2000"))
        self.assertEqual(self._layer_qty(self.batch_b), Decimal("0"))
        self.assertEqual(self._layer_qty(self.batch_a), Decimal("10"))

    def test_delivery_note_from_batch_uses_batch_layer_cost(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-RB-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        order_line = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("10"), unit_price=Decimal("300"), tax_rate=Decimal("0")
        )
        note = DeliveryNote.objects.create(
            company=self.company,
            branch=self.branch,
            sales_order=order,
            number="DN-RB-1",
            delivery_date=self.today,
        )
        dn_line = DeliveryNoteLine.objects.create(
            delivery_note=note, order_line=order_line, product=self.product, quantity=Decimal("10"), batch=self.batch_b
        )
        post_delivery_note(note, created_by=self.user)
        dn_line.refresh_from_db()
        self.assertEqual(dn_line.total_cost, Decimal("2000"))
        self.assertEqual(self._gl("1210"), Decimal("2000"))
        self.assertEqual(self._gl("1200"), Decimal("-2000"))
        self.assertEqual(self._layer_qty(self.batch_b), Decimal("0"))
        self.assertEqual(self._layer_qty(self.batch_a), Decimal("10"))


class ReverseInvoiceWithLineLinkedReturnTests(_RetailBase):
    """البند ٥: مرتجع مرتبط ببند الفاتورة فقط يمنع العكس المباشر."""

    def setUp(self):
        super().setUp()
        self.product = self._product("REV-5")
        self._receive(self.product, 10, 50)
        self.invoice, self.invoice_line = self._sell(self.product, 2, 100)
        self.return_doc = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=None,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=self.return_doc,
            product=self.product,
            invoice_line=self.invoice_line,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(self.return_doc, created_by=self.user, branch=self.branch)
        self.assertEqual(self._gl("1100"), Decimal("0"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        self.before_1200 = self._gl("1200")

    def test_direct_reverse_is_refused(self):
        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.POSTED)
        # 1100 لم تنقلب دائنًا و1200 لم يتضخّم.
        self.assertEqual(self._gl("1100"), Decimal("0"))
        self.assertEqual(self._gl("1200"), self.before_1200)

    def test_linked_path_reverses_return_then_invoice(self):
        reverse_sales_invoice_and_returns(self.invoice, created_by=self.user, reason="عكس مرتبط في اختبار")
        self.invoice.refresh_from_db()
        self.return_doc.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(self.return_doc.status, SalesReturn.Status.REVERSED)
        self.assertEqual(self._gl("1100"), Decimal("0"))
        self.assertEqual(self._gl("1200"), self.before_1200)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
