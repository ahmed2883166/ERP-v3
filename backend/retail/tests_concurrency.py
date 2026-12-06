"""RISK-011: تحصيل عميل ودفع مورّد متزامنان لا يتجاوزان المستحق."""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase

from accounting.services import get_account
from contracting.tests_concurrency import run_concurrent
from partners.models import Customer, Supplier
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, SupplierPayment
from purchasing.services import create_supplier_payment, post_purchase_invoice
from purchasing.tests import make_company
from retail.models import CustomerReceipt, Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


class PartnerConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )

    def test_concurrent_customer_collections_reject_excess(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-C",
            purchase_price=Decimal("0"),
            sale_price=Decimal("10000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="S-C-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=service, quantity=Decimal("1"), unit_price=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=self.user)

        def collect():
            return create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=Customer.objects.get(pk=customer.pk),
                treasury_account=self.cash,
                amount=Decimal("8000"),
                receipt_date=self.today,
                created_by=self.user,
            ).pk

        results = run_concurrent(collect)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(CustomerReceipt.objects.filter(customer=customer).count(), 1)

    def test_concurrent_supplier_payments_reject_excess(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="C-1",
            purchase_price=Decimal("10000"),
            sale_price=Decimal("12000"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="P-C-1",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_cost=Decimal("10000"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=self.user)

        def pay():
            return create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=Supplier.objects.get(pk=supplier.pk),
                treasury_account=self.cash,
                payment_date=self.today,
                amount=Decimal("8000"),
                user=self.user,
            ).pk

        results = run_concurrent(pay)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(SupplierPayment.objects.filter(supplier=supplier).count(), 1)
