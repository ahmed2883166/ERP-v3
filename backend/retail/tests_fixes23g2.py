"""fixes23 G2 — أقفال الصف قبل فحص الحالة/الرصيد (بنود 2،4،5،6،8)."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockAdjustment,
    StockAdjustmentLine,
    StockCountLine,
    StockCountSession,
)
from retail.services import (
    approve_count_session,
    check_credit_limit,
    post_sales_invoice,
    post_sales_return,
    post_stock_adjustment,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from retail.tracking import receive_batch


class Fixes23G2LockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="G2-1",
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
            source_id="G2-OPEN",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _stock(self):
        return Stock.objects.get(branch=self.branch, product=self.product).quantity

    def _posted_invoice(self, number, qty="2", price="100"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def test_stale_sales_return_cannot_post_twice(self):
        invoice = self._posted_invoice("INV-G2")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="SR-G2",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        stale = SalesReturn.objects.get(pk=ret.pk)
        post_sales_return(ret, created_by=self.user)
        with self.assertRaises(ValueError):
            post_sales_return(stale, created_by=self.user)
        self.assertEqual(self._stock(), Decimal("19"))

    def test_receive_batch_accumulates_quantity_and_weighted_cost(self):
        kwargs = dict(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="B-G2",
            expiry_date=None,
        )
        receive_batch(**kwargs, quantity=Decimal("100"), unit_cost=Decimal("10"))
        receive_batch(**kwargs, quantity=Decimal("20"), unit_cost=Decimal("20"))
        batch = receive_batch(**kwargs, quantity=Decimal("20"), unit_cost=Decimal("20"))
        self.assertEqual(batch.quantity, Decimal("140"))
        # متوسط مرحلي: (100*10+20*20)/120=11.6667 ثم (120*11.6667+20*20)/140=12.8572
        self.assertEqual(batch.unit_cost, Decimal("12.8572"))

    def test_stale_stock_adjustment_cannot_post_twice(self):
        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            number="ADJ-G2",
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("20"),
            counted_quantity=Decimal("18"),
        )
        stale = StockAdjustment.objects.get(pk=adjustment.pk)
        post_stock_adjustment(adjustment, created_by=self.user)
        with self.assertRaises(ValueError):
            post_stock_adjustment(stale, created_by=self.user)
        self.assertEqual(self._stock(), Decimal("18"))

    def test_stale_count_session_cannot_approve_twice(self):
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number="CNT-G2",
            count_date=self.today,
            created_by=self.user,
        )
        line = StockCountLine.objects.create(session=session, product=self.product)
        start_count_session(session)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "18"}])
        submit_count_session(session)
        stale = StockCountSession.objects.get(pk=session.pk)
        approver = type(self.user).objects.create_user(username="g2-approver", password="x")
        approve_count_session(session, created_by=approver)
        with self.assertRaises(ValueError):
            approve_count_session(stale, created_by=approver)
        self.assertEqual(self._stock(), Decimal("18"))
        self.assertEqual(StockAdjustment.objects.filter(company=self.company).count(), 1)

    def test_credit_limit_recomputed_after_first_posting(self):
        self.customer.credit_limit = Decimal("1000")
        self.customer.save(update_fields=["credit_limit"])
        self._posted_invoice("INV-G2-C1", qty="7", price="100")  # مستحق 700
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-G2-C2",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            total=Decimal("400"),
        )
        with self.assertRaises(ValueError):
            check_credit_limit(invoice)
