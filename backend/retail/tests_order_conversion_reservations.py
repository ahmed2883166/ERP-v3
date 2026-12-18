from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D
from threading import Barrier

from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from audit.models import AuditLog
from audit.services import log_action
from core.models import Currency
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesOrder, SalesOrderLine
from retail.services import (
    _reload_locked_sales_invoice,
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

    def _legacy_invoice(self, **fields):
        values = {"payment_method": SalesInvoice.PaymentMethod.CREDIT, **fields}
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_order=self.order,
            invoice_date=date.today(),
            **values,
        )
        log_action(
            user=self.user,
            company=self.company,
            branch=self.branch,
            action="create",
            resource_type="sales_invoice",
            object_id=invoice.pk,
            details={"source": "sales_order", "order": self.order.number},
        )
        return invoice

    def test_ambiguous_legacy_cancellation_warns_without_unlocking_any_quantity(self):
        duplicate = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=D("1"),
            unit_price=D("1"),
            invoiced_quantity=D("1"),
        )
        invoice = self._legacy_invoice(status=SalesInvoice.Status.APPROVED)
        SalesInvoiceLine.objects.create(invoice=invoice, product=self.product, quantity=D("1"), unit_price=D("1"))
        client = APIClient()
        client.force_authenticate(user=self.approver)
        response = client.post(f"/api/retail/invoices/{invoice.pk}/cancel/", {"reason": "اختبار قديم"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("لم يُحرَّر", response.data["order_reservation_warning"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.CANCELLED)
        duplicate.refresh_from_db()
        self.line.refresh_from_db()
        self.assertEqual((duplicate.invoiced_quantity, self.line.invoiced_quantity), (D("1"), D("0")))
        warning = AuditLog.objects.get(
            company=self.company, resource_type="sales_order", object_id=self.order.pk, action="warn"
        )
        self.assertEqual(warning.details["invoice_id"], invoice.pk)

    def test_ambiguous_legacy_draft_delete_retains_order_audit_even_after_invoice_is_gone(self):
        invoice = self._legacy_invoice()
        SalesInvoiceLine.objects.create(invoice=invoice, product=self.product, quantity=D("1"), unit_price=D("1"))
        self.line.invoiced_quantity = D("2")
        self.line.save(update_fields=["invoiced_quantity"])
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.delete(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("لم يُحرَّر", response.data["order_reservation_warning"])
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, D("2"))
        self.assertFalse(SalesInvoice.objects.filter(pk=invoice.pk).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company, resource_type="sales_order", object_id=self.order.pk, action="warn"
            ).exists()
        )

    def test_legacy_fx_reserved_discount_uses_original_posted_rate_not_mutable_metadata(self):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        self.assertNotEqual(usd, self.company.currency)
        journal = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=date.today(),
            currency=usd,
            exchange_rate=D("40"),
            status=JournalEntry.Status.POSTED,
        )
        invoice = self._legacy_invoice(
            status=SalesInvoice.Status.POSTED,
            currency=usd,
            exchange_rate=D("99"),
            discount_total=D("0.20"),
            journal_entry=journal,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=D("1"), unit_price=D("1"), discount_amount=D("0.01")
        )
        self.line.invoiced_quantity = D("1")
        self.line.discount_amount = D("0.60")
        self.line.save(update_fields=["invoiced_quantity", "discount_amount", "line_total"])
        self.order.discount_total = D("0.50")
        compute_order_totals(self.order)
        self.order.save()
        replacement = self._convert("2")
        self.assertEqual(self._discounts([replacement]), [(D("0.30"), D("0.20"))])

    def test_reload_locks_concrete_fields_without_replacing_model_state(self):
        invoice = self._convert()
        state = invoice._state
        SalesInvoice.objects.filter(pk=invoice.pk).update(notes="تحديث أحدث")
        _reload_locked_sales_invoice(invoice)
        self.assertIs(invoice._state, state)
        self.assertEqual(invoice.notes, "تحديث أحدث")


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
