"""قفل أمر الشراء الموحّد + تدقيق الإلغاء ومرتجع الشراء.

الاعتماد والإلغاء وتحديث حالة الاستلام تمر كلها بقفل الرأس
والبنود نفسه (_lock_purchase_order) الذي تستخدمه إذون الاستلام
والفواتير، فلا تُكتب حالة من قراءة قديمة ولا تتعارض الحالة مع
الكميات المستلمة. إلغاء الأمر وترحيل/عكس مرتجع الشراء تُسجَّل
في سجل التدقيق كاعتماد الأمر وترحيل فاتورته.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TestCase, TransactionTestCase

from audit.models import AuditLog
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseReturn,
)
from purchasing.services import (
    approve_purchase_order,
    cancel_purchase_order,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    refresh_order_receipt_status,
    reverse_purchase_return,
)
from purchasing.tests import make_company
from retail.models import Product


class PoLockAuditBase:
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="PO-LOCK-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        self.today = datetime.date.today()
        self._seq = 0

    def _order(self, status=PurchaseOrder.Status.APPROVED, lines=(("10", "0"),)):
        self._seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{self._seq}",
            order_date=self.today,
            status=status,
            total=Decimal("500"),
        )
        for qty, received in lines:
            order.lines.create(
                product=self.product,
                quantity=Decimal(qty),
                received_quantity=Decimal(received),
                unit_cost=Decimal("50"),
                tax_rate=Decimal("0"),
            )
        return order

    def _audit(self, resource_type, object_id, action=None):
        qs = AuditLog.objects.filter(company=self.company, resource_type=resource_type, object_id=object_id)
        if action:
            qs = qs.filter(action=action)
        return qs


class PoStatusLockTests(PoLockAuditBase, TestCase):
    def test_stale_cancel_refused_after_receipt_committed(self):
        order = self._order()
        stale = PurchaseOrder.objects.get(pk=order.pk)
        # استلام متزامن التزم بعد قراءة الكائن القديم.
        order.lines.update(received_quantity=Decimal("4"))
        PurchaseOrder.objects.filter(pk=order.pk).update(status=PurchaseOrder.Status.PARTIAL)
        with self.assertRaises(ValueError):
            cancel_purchase_order(stale, user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIAL)
        self.assertEqual(self._audit("purchase_order", order.pk, "cancel").count(), 0)

    def test_cancel_refused_when_received_quantity_despite_approved_status(self):
        order = self._order(lines=(("10", "4"),))
        with self.assertRaises(ValueError):
            cancel_purchase_order(order, user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)

    def test_stale_approve_refused_after_cancel(self):
        order = self._order(status=PurchaseOrder.Status.DRAFT)
        stale = PurchaseOrder.objects.get(pk=order.pk)
        cancel_purchase_order(order, user=self.user)
        with self.assertRaises(ValueError):
            approve_purchase_order(stale, user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.CANCELLED)

    def test_cancel_logs_audit_once_and_second_cancel_refused(self):
        order = self._order()
        cancel_purchase_order(order, user=self.user)
        self.assertEqual(order.status, PurchaseOrder.Status.CANCELLED)
        logs = list(self._audit("purchase_order", order.pk, "cancel"))
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].user_id, self.user.pk)
        self.assertEqual(logs[0].label, order.number)
        self.assertEqual(logs[0].details["previous_status"], PurchaseOrder.Status.APPROVED)
        with self.assertRaises(ValueError):
            cancel_purchase_order(order, user=self.user)
        self.assertEqual(self._audit("purchase_order", order.pk, "cancel").count(), 1)

    def test_refresh_status_per_line_not_by_total(self):
        # بند تجاوز كميته لا يعوّض بندًا لم يُستلم: المجموع مكتمل
        # لكن الحالة جزئية.
        order = self._order(lines=(("10", "20"), ("10", "0")))
        refresh_order_receipt_status(order)
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIAL)
        order.lines.update(received_quantity=Decimal("10"))
        refresh_order_receipt_status(order)
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)

    def test_refresh_zero_received_back_to_approved_and_cancelled_untouched(self):
        order = self._order(status=PurchaseOrder.Status.PARTIAL)
        refresh_order_receipt_status(order)
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)
        cancelled = self._order(status=PurchaseOrder.Status.CANCELLED, lines=(("10", "4"),))
        refresh_order_receipt_status(cancelled)
        cancelled.refresh_from_db()
        self.assertEqual(cancelled.status, PurchaseOrder.Status.CANCELLED)

    def test_purchase_return_post_and_reverse_log_audit(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-RET-AUDIT",
            invoice_date=self.today,
        )
        invoice_line = invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=self.user)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-AUDIT",
            return_date=self.today,
        )
        pr.lines.create(
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        reverse_purchase_return(pr, user=self.user)
        actions = list(self._audit("purchase_return", pr.pk).order_by("id").values_list("action", "user_id", "label"))
        self.assertEqual(
            actions,
            [("post", self.user.pk, "PR-AUDIT"), ("reverse", self.user.pk, "PR-AUDIT")],
        )


class PoConcurrencyTests(PoLockAuditBase, TransactionTestCase):
    serialized_rollback = True

    def _run_two(self, fn_a, fn_b):
        barrier = threading.Barrier(2)
        results = {}

        def worker(key, fn):
            try:
                barrier.wait(timeout=30)
                results[key] = ("ok", fn())
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results[key] = ("err", str(exc))
            finally:
                connection.close()

        threads = [
            threading.Thread(target=worker, args=("a", fn_a)),
            threading.Thread(target=worker, args=("b", fn_b)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return results

    def test_concurrent_cancel_vs_goods_receipt_status_matches_quantities(self):
        order = self._order()
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-RACE",
            receipt_date=self.today,
        )
        grn.lines.create(
            purchase_order_line=order.lines.get(),
            product=self.product,
            received_quantity=Decimal("4"),
            unit_cost=Decimal("50"),
        )

        def do_cancel():
            return cancel_purchase_order(PurchaseOrder.objects.get(pk=order.pk), user=self.user).status

        def do_receipt():
            return post_goods_receipt(GoodsReceiptNote.objects.get(pk=grn.pk), user=self.user).status

        results = self._run_two(do_cancel, do_receipt)
        # واحد فقط ينجح، والحالة النهائية تطابق الكمية المستلمة.
        self.assertEqual(sorted(r[0] for r in results.values()), ["err", "ok"], results)
        order.refresh_from_db()
        received = order.lines.get().received_quantity
        if results["b"][0] == "ok":
            self.assertEqual(order.status, PurchaseOrder.Status.PARTIAL)
            self.assertEqual(received, Decimal("4"))
            self.assertEqual(self._audit("purchase_order", order.pk, "cancel").count(), 0)
        else:
            self.assertEqual(order.status, PurchaseOrder.Status.CANCELLED)
            self.assertEqual(received, Decimal("0"))
            self.assertEqual(self._audit("purchase_order", order.pk, "cancel").count(), 1)

    def test_concurrent_double_cancel_one_audit_log(self):
        order = self._order()

        def do_cancel():
            return cancel_purchase_order(PurchaseOrder.objects.get(pk=order.pk), user=self.user).status

        results = self._run_two(do_cancel, do_cancel)
        self.assertEqual(sorted(r[0] for r in results.values()), ["err", "ok"], results)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.CANCELLED)
        self.assertEqual(self._audit("purchase_order", order.pk, "cancel").count(), 1)
