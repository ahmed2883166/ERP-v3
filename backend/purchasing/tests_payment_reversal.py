"""عكس دفعة مورّد مترابط (fixes12): قيد وخزينة ومستحق وتخصيصات."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from purchasing.models import PurchaseInvoice, SupplierPayment
from purchasing.services import create_supplier_payment, reverse_supplier_payment, supplier_outstanding
from purchasing.tests import make_company
from retail.models import Product
from treasury.models import TreasuryAccount


class SupplierPaymentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        from partners.services import create_supplier_with_opening

        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
            branch=self.branch,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.today = datetime.date.today()
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": "10", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{self.invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _pay_allocated(self, amount="500"):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal(amount),
            user=self.user,
            allocations=[{"invoice": self.invoice_id, "amount": amount}],
            confirm_negative_treasury=True,
        )

    def _gl2000(self):
        agg = JournalLine.objects.filter(
            entry__company=self.company,
            account__code="2000",
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    def test_reverse_restores_outstanding_treasury_and_gl(self):
        payment = self._pay_allocated()
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9500.00"))
        self.assertEqual(self._gl2000(), Decimal("0.00"))

        reversed_payment = reverse_supplier_payment(payment, user=self.user)

        # الأصل محفوظ بحالة معكوسة وقيد عكس مربوط.
        self.assertEqual(SupplierPayment.objects.count(), 1)
        self.assertEqual(reversed_payment.status, SupplierPayment.Status.REVERSED)
        self.assertIsNotNone(reversed_payment.reversal_entry_id)
        self.assertEqual(reversed_payment.reversal_entry.reversal_of_id, payment.treasury_transaction.journal_entry_id)
        # المستحق والتخصيص والخزينة والأستاذ عادت كما كانت.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))
        self.assertEqual(self._gl2000(), Decimal("500.00"))
        resp = self.client.get(f"/api/purchasing/invoices/{self.invoice_id}/")
        self.assertEqual(Decimal(resp.data["remaining_amount"]), Decimal("500"))
        self.assertEqual(resp.data["payment_status"], "unpaid")

    def test_double_reverse_refused(self):
        payment = self._pay_allocated()
        reverse_supplier_payment(payment, user=self.user)
        with self.assertRaises(ValueError):
            reverse_supplier_payment(payment, user=self.user)

    def test_reverse_via_api(self):
        payment = self._pay_allocated("200")
        resp = self.client.post(f"/api/purchasing/payments/{payment.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        resp = self.client.post(f"/api/purchasing/payments/{payment.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_reverse_refused_when_allocated_invoice_reversed(self):
        """تغيير سياسة مقصود (١٦ ديسمبر ٢٠٢٦): عكس فاتورة عليها تخصيص حيّ
        مرفوض — كان يترك التخصيص على فاتورة ملغاة ويفصل 2000 عن مستحق
        المورّد. يُعكس التخصيص أولًا (بعكس الدفعة) ثم تُعكس الفاتورة."""
        payment = self._pay_allocated()
        resp = self.client.post(f"/api/purchasing/invoices/{self.invoice_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("دفعة مخصَّصة", str(resp.data["detail"]))
        # لا أثر: الفاتورة ما زالت مرحّلة والدفعة قائمة.
        self.assertEqual(PurchaseInvoice.objects.get(pk=self.invoice_id).status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

        # بعد عكس الدفعة لم يعد التخصيص ساريًا، فالعكس يمرّ.
        reverse_supplier_payment(payment, user=self.user)
        resp = self.client.post(f"/api/purchasing/invoices/{self.invoice_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(PurchaseInvoice.objects.get(pk=self.invoice_id).status, PurchaseInvoice.Status.REVERSED)
