"""fixes23 G21 (67/68): قفل أمر الشراء عند اعتماد استلام الخدمة،
وقفل إيصال التحصيل عند ترحيل استرداد العميل."""

import datetime
from decimal import Decimal

from purchasing.models import PurchaseOrder
from retail.services import create_customer_receipt

from .models import CustomerRefund, PurchaseServiceAcceptance, PurchaseServiceAcceptanceLine
from .services import accept_service_acceptance, customer_refunded_total, post_customer_refund
from .tests import ProcurementBaseTests


class CustomerRefundLockTests(ProcurementBaseTests):
    def test_two_700_refunds_on_1000_receipt_cannot_both_post(self):
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )
        refunds = [
            CustomerRefund.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                receipt=receipt,
                treasury_account=self.cash,
                number=f"CREF-{i}",
                refund_date=datetime.date.today(),
                amount=Decimal("700"),
            )
            for i in (1, 2)
        ]
        post_customer_refund(refunds[0], user=self.user)
        with self.assertRaises(ValueError):
            post_customer_refund(refunds[1], user=self.user)
        self.assertEqual(customer_refunded_total(receipt), Decimal("700.00"))
        refunds[1].refresh_from_db()
        self.assertEqual(refunds[1].status, CustomerRefund.Status.DRAFT)
        # نفس المستند لا يُرحَّل مرتين.
        with self.assertRaises(ValueError):
            post_customer_refund(refunds[0], user=self.user)
        self.assertEqual(customer_refunded_total(receipt), Decimal("700.00"))


class ServiceAcceptanceLockTests(ProcurementBaseTests):
    def _order(self, qty="10"):
        order = self._create_order(qty=qty)
        self._approve_order(order["id"])
        return PurchaseOrder.objects.get(pk=order["id"])

    def _acceptance(self, order, quantities, number):
        acc = PurchaseServiceAcceptance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=number,
            acceptance_date=datetime.date.today(),
        )
        for qty in quantities:
            PurchaseServiceAcceptanceLine.objects.create(
                acceptance=acc,
                purchase_order_line=order.lines.first(),
                quantity_accepted=Decimal(qty),
            )
        return acc

    def test_second_acceptance_rechecks_remaining(self):
        order = self._order(qty="10")
        first = self._acceptance(order, ["7"], "SA-1")
        second = self._acceptance(order, ["7"], "SA-2")
        accept_service_acceptance(first, user=self.user)
        with self.assertRaises(ValueError):
            accept_service_acceptance(second, user=self.user)
        second.refresh_from_db()
        self.assertEqual(second.status, PurchaseServiceAcceptance.Status.DRAFT)
        # نفس المستند لا يُعتمد مرتين.
        with self.assertRaises(ValueError):
            accept_service_acceptance(first, user=self.user)

    def test_duplicate_lines_in_one_acceptance_are_summed(self):
        order = self._order(qty="10")
        acc = self._acceptance(order, ["6", "6"], "SA-3")
        with self.assertRaises(ValueError):
            accept_service_acceptance(acc, user=self.user)
        acc.refresh_from_db()
        self.assertEqual(acc.status, PurchaseServiceAcceptance.Status.DRAFT)
