from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D
from threading import Barrier

from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesOrder, SalesOrderLine
from retail.services import (
    approve_sales_invoice,
    cancel_approved_sales_invoice,
    compute_order_totals,
    convert_order_to_invoice,
    delete_sales_invoice_draft,
    post_sales_invoice,
    reverse_sales_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver, make_company


def scenario(cls):
    cls.company, cls.branch, cls.user = make_company()
    cls.approver = make_approver(cls.company, cls.branch)
    cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
    cls.product = Product.objects.create(
        company=cls.company,
        name="صنف",
        sku="ORD-01",
        sale_price=D("1"),
        purchase_price=D("0.20"),
    )
    receive_stock(
        company=cls.company,
        branch=cls.branch,
        product=cls.product,
        quantity=D("10"),
        unit_cost=D("0.20"),
        source_type="test",
        source_id="order-stock",
    )
    cls.order = SalesOrder.objects.create(
        company=cls.company,
        branch=cls.branch,
        customer=cls.customer,
        number="SO-01",
        order_date=date.today(),
        status=SalesOrder.Status.CONFIRMED,
        discount_total=D("0.01"),
    )
    cls.line = SalesOrderLine.objects.create(
        order=cls.order,
        product=cls.product,
        quantity=D("3"),
        unit_price=D("1"),
        discount_amount=D("0.01"),
    )
    compute_order_totals(cls.order)
    cls.order.save()


class OrderConversionReservationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        scenario(cls)

    def _convert(self, qty="1"):
        return convert_order_to_invoice(self.order, created_by=self.user, quantities={self.line.pk: D(qty)})

    def _discounts(self, invoices):
        return [(inv.discount_total, inv.lines.get().discount_amount) for inv in invoices]

    def _approve(self, invoice):
        submit_sales_invoice(invoice, user=self.user)
        return approve_sales_invoice(invoice, user=self.approver)

    def test_three_conversions_conserve_one_cent_both_budgets(self):
        invoices = [self._convert() for _ in range(3)]
        self.assertEqual(self._discounts(invoices), [(D("0"), D("0")), (D("0.01"), D("0.01")), (D("0"), D("0"))])
        self.assertEqual({inv.lines.get().sales_order_line_id for inv in invoices}, {self.line.pk})
        self.assertFalse(JournalEntry.objects.filter(source_type="sales_invoice", company=self.company).exists())

    def test_delete_middle_draft_and_reconvert_actual_remaining_discount(self):
        a, middle, c = [self._convert() for _ in range(3)]
        delete_sales_invoice_draft(middle, created_by=self.user)
        replacement = self._convert()
        self.assertEqual(
            self._discounts([a, c, replacement]), [(D("0"), D("0")), (D("0"), D("0")), (D("0.01"), D("0.01"))]
        )

    def test_reverse_middle_posted_and_reconvert_actual_remaining_discount(self):
        a, middle, c = [self._convert() for _ in range(3)]
        post_sales_invoice(self._approve(middle), created_by=self.user)
        reverse_sales_invoice(middle, created_by=self.user)
        replacement = self._convert()
        self.assertEqual(
            self._discounts([a, c, replacement]), [(D("0"), D("0")), (D("0"), D("0")), (D("0.01"), D("0.01"))]
        )
        middle.refresh_from_db()
        self.assertEqual(middle.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(middle.journal_entry.status, JournalEntry.Status.REVERSED)

    def test_cancel_exact_reservation_once_and_no_new_journal(self):
        first, middle, third = [self._convert() for _ in range(3)]
        self._approve(middle)
        before = JournalEntry.objects.filter(company=self.company).count()
        cancel_approved_sales_invoice(middle, user=self.approver, reason="اختبار الإلغاء")
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, D("2"))
        with self.assertRaises(ValueError):
            cancel_approved_sales_invoice(middle, user=self.approver, reason="مرة ثانية")
        replacement = self._convert()
        self.assertEqual(self._discounts([first, third, replacement])[-1], (D("0.01"), D("0.01")))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)

    def test_manual_invoice_cancel_or_delete_does_not_release_other_reservation(self):
        self._convert("2")
        for cancel in (True, False):
            manual = SalesInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                sales_order=self.order,
                invoice_date=date.today(),
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                status=SalesInvoice.Status.APPROVED if cancel else SalesInvoice.Status.DRAFT,
            )
            SalesInvoiceLine.objects.create(invoice=manual, product=self.product, quantity=D("1"), unit_price=D("1"))
            if cancel:
                cancel_approved_sales_invoice(manual, user=self.approver, reason="ربط يدوي")
            else:
                delete_sales_invoice_draft(manual, created_by=self.user)
            self.line.refresh_from_db()
            self.assertEqual(self.line.invoiced_quantity, D("2"))
        self.assertEqual(self._convert().lines.get().quantity, D("1"))

    def test_edit_replaces_quantity_and_discounts_atomically_then_converts_remaining(self):
        invoice = self._convert("2")
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/retail/invoices/{invoice.pk}/"
        body = {
            "discount_total": "0",
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "1", "discount_amount": "0"}],
        }
        r = client.patch(url, body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, D("1"))
        self.assertEqual(invoice.lines.get().sales_order_line_id, self.line.pk)
        r = client.patch(url, {**body, "discount_total": "0.02"}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, D("1"))
        replacement = self._convert("2")
        self.assertEqual(self._discounts([replacement]), [(D("0.01"), D("0.01"))])

    def test_duplicate_payload_rejected_before_dictionary_collapses_quantities(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/retail/orders/{self.order.pk}/convert_to_invoice/"
        row = {"line": self.line.pk, "quantity": "2"}
        r = client.post(url, {"lines": [row, row]}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, D("0"))


class ConcurrentOrderConversionReservationTests(TransactionTestCase):
    def test_competing_conversions_do_not_consume_same_reservation(self):
        self.assertEqual(connections["default"].vendor, "postgresql")
        scenario(self)
        barrier = Barrier(2, timeout=10)

        def make_invoice():
            close_old_connections()
            try:
                order = SalesOrder.objects.get(pk=self.order.pk)
                barrier.wait()
                try:
                    return convert_order_to_invoice(order, quantities={self.line.pk: D("2")}).pk
                except ValueError as exc:
                    if "تتجاوز المتبقي" not in str(exc):
                        raise
                    return None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(make_invoice) for _ in range(2)]
            results = [result.result(timeout=15) for result in calls]
        self.line.refresh_from_db()
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self.line.invoiced_quantity, D("2"))
        self.assertEqual(self.order.invoices.count(), 1)
