"""شراء نقدي: دفعة كاملة في معاملة ترحيل الفاتورة + حارس تاريخ مستقبلي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, PurchaseInvoiceLine, SupplierPayment
from purchasing.services import (
    create_supplier_advance,
    post_purchase_invoice,
    post_supplier_payment,
    reverse_purchase_invoice,
)
from purchasing.tests import make_company
from rest_framework.test import APIClient

from core.models import Branch, Company
from retail.models import Product, Stock
from warehouses.models import Warehouse
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class CashPurchaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        self.supplier.refresh_from_db()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف نقدي",
            sku="CASH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="تمويل",
            created_by=self.user,
        )

    def _invoice(self, number, *, method="CASH", treasury=True):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
            payment_method=method,
            treasury_account=self.cash if treasury else None,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_cash_invoice_posts_full_payment_atomically(self):
        invoice = self._invoice("PI-CASH")
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()

        payment = SupplierPayment.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertEqual(payment.amount, Decimal("500.00"))
        self.assertEqual(payment.payment_date, self.today)
        allocation = PaymentAllocation.objects.get(payment=payment)
        self.assertEqual(allocation.invoice_id, invoice.pk)
        self.assertEqual(allocation.amount, Decimal("500.00"))
        # الخزينة نقصت 500، والمخزون دخل، والفاتورة مسددة بالكامل.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("4500.00"))
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=self.product).quantity, Decimal("10")
        )

    def test_cash_invoice_without_treasury_refused_and_nothing_posted(self):
        invoice = self._invoice("PI-CASH-NO", treasury=False)
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(invoice, user=self.user)
        self.assertIn("حساب خزينة", str(ctx.exception))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertIsNone(invoice.journal_entry_id)
        self.assertFalse(SupplierPayment.objects.filter(supplier=self.supplier).exists())
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.product).exists())

    def test_credit_invoice_creates_no_payment(self):
        invoice = self._invoice("PI-CREDIT", method="CREDIT")
        post_purchase_invoice(invoice, user=self.user)
        self.assertFalse(SupplierPayment.objects.filter(supplier=self.supplier).exists())

    def test_reverse_cash_invoice_refused_while_payment_posted(self):
        invoice = self._invoice("PI-CASH-REV")
        post_purchase_invoice(invoice, user=self.user)
        with self.assertRaises(ValueError) as ctx:
            reverse_purchase_invoice(invoice, user=self.user)
        self.assertIn("دفعة", str(ctx.exception))

    def test_future_supplier_payment_refused(self):
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today + datetime.timedelta(days=3),
            amount=Decimal("100"),
            status=SupplierPayment.Status.DRAFT,
        )
        with self.assertRaises(ValueError) as ctx:
            post_supplier_payment(payment, user=self.user)
        self.assertIn("المستقبل", str(ctx.exception))

    def test_future_supplier_advance_refused(self):
        with self.assertRaises(ValueError) as ctx:
            create_supplier_advance(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                amount=Decimal("100"),
                advance_date=self.today + datetime.timedelta(days=2),
                user=self.user,
            )
        self.assertIn("المستقبل", str(ctx.exception))

    def _warehouse(self, code, company=None, branch=None):
        return Warehouse.objects.create(
            company=company or self.company,
            branch=branch or self.branch,
            code=code,
            name=f"مخزن {code}",
            is_default=False,
        )

    def test_direct_purchase_into_non_default_warehouse(self):
        """شراء مباشر على مخزن غير افتراضي: تدخل فيه، والافتراضي ما يتلمسش."""
        default_wh = self._warehouse("WH-DEF")
        Warehouse.objects.filter(company=self.company, branch=self.branch).update(is_default=False)
        default_wh.is_default = True
        default_wh.save(update_fields=["is_default"])
        other = self._warehouse("WH-OTHER")

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-WH",
            invoice_date=self.today,
            warehouse=other,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, warehouse=other, product=self.product).quantity,
            Decimal("5"),
        )
        self.assertFalse(
            Stock.objects.filter(
                company=self.company, branch=self.branch, warehouse=default_wh, product=self.product
            ).exists()
        )
        # العكس يسحب من المخزن نفسه لا من الافتراضي.
        reverse_purchase_invoice(invoice, user=self.user)
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, warehouse=other, product=self.product).quantity,
            Decimal("0"),
        )

    def test_other_company_warehouse_refused(self):
        other_company = Company.objects.create(name="شركة أخرى", currency=self.company.currency)
        other_branch = Branch.objects.create(company=other_company, name="فرع آخر")
        foreign_wh = self._warehouse("WH-FOREIGN", company=other_company, branch=other_branch)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "warehouse": foreign_wh.pk,
                "lines": [{"product": self.product.pk, "quantity": "5", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("warehouse", resp.data)
