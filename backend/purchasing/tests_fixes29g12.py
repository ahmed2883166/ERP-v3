"""fixes29 G12: تخصيص الدفعة/التحصيل لا يعبر فرعًا آخر."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.models import Branch
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, SupplierPayment
from purchasing.serializers import SupplierPaymentSerializer
from purchasing.services import create_supplier_payment
from purchasing.tests import make_company
from retail.models import CustomerReceipt, ReceiptAllocation, SalesInvoice
from retail.serializers import CustomerReceiptSerializer
from retail.services import create_customer_receipt
from treasury.models import TreasuryAccount


class CrossBranchAllocationTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.user = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="الفرع ب")
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch_b,
            name="خزينة الفرع ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("20000"),
        )
        self.cash_a = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch_a,
            name="خزينة الفرع أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("20000"),
        )
        self.purchase_invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch_a,
            supplier=self.supplier,
            number="PI-G12-A",
            invoice_date=self.today,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("10000"),
        )
        self.sales_invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch_a,
            customer=self.customer,
            number="SI-G12-A",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("10000"),
        )

    def test_supplier_payment_service_rejects_cross_branch_allocation(self):
        with self.assertRaisesMessage(ValueError, "لا تُخصَّص دفعة فرع على فاتورة فرع آخر"):
            create_supplier_payment(
                company=self.company,
                branch=self.branch_b,
                supplier=self.supplier,
                treasury_account=self.cash_b,
                payment_date=self.today,
                amount=Decimal("10000"),
                allocations=[{"invoice": self.purchase_invoice.pk, "amount": Decimal("10000")}],
                user=self.user,
            )
        self.assertEqual(SupplierPayment.objects.count(), 0)
        self.assertEqual(PaymentAllocation.objects.count(), 0)
        self.cash_b.refresh_from_db()
        self.assertEqual(self.cash_b.current_balance, Decimal("20000"))

    def test_customer_receipt_service_rejects_cross_branch_allocation(self):
        with self.assertRaisesMessage(ValueError, "لا يُخصَّص تحصيل فرع على فاتورة فرع آخر"):
            create_customer_receipt(
                company=self.company,
                branch=self.branch_b,
                customer=self.customer,
                treasury_account=self.cash_b,
                receipt_date=self.today,
                amount=Decimal("10000"),
                allocations=[{"invoice": self.sales_invoice.pk, "amount": Decimal("10000")}],
                created_by=self.user,
            )
        self.assertEqual(CustomerReceipt.objects.count(), 0)
        self.assertEqual(ReceiptAllocation.objects.count(), 0)
        self.cash_b.refresh_from_db()
        self.assertEqual(self.cash_b.current_balance, Decimal("20000"))

    def test_supplier_payment_serializer_rejects_cross_branch_and_accepts_same_branch(self):
        data = {
            "branch": self.branch_b.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash_b.pk,
            "payment_date": str(self.today),
            "amount": "10000",
            "allocations_input": [{"invoice": self.purchase_invoice.pk, "amount": "10000"}],
        }
        serializer = SupplierPaymentSerializer(data=data, context={"company": self.company})
        self.assertFalse(serializer.is_valid())
        self.assertIn("لا تُخصَّص دفعة فرع على فاتورة فرع آخر", str(serializer.errors))

        data.update(branch=self.branch_a.pk, treasury_account=self.cash_a.pk)
        serializer = SupplierPaymentSerializer(data=data, context={"company": self.company})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_customer_receipt_serializer_rejects_cross_branch_and_accepts_same_branch(self):
        data = {
            "branch": self.branch_b.pk,
            "customer": self.customer.pk,
            "treasury_account": self.cash_b.pk,
            "receipt_date": str(self.today),
            "amount": "10000",
            "allocations_input": [{"invoice": self.sales_invoice.pk, "amount": "10000"}],
        }
        serializer = CustomerReceiptSerializer(data=data, context={"company": self.company})
        self.assertFalse(serializer.is_valid())
        self.assertIn("لا يُخصَّص تحصيل فرع على فاتورة فرع آخر", str(serializer.errors))

        data.update(branch=self.branch_a.pk, treasury_account=self.cash_a.pk)
        serializer = CustomerReceiptSerializer(data=data, context={"company": self.company})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_same_branch_allocations_still_work(self):
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch_a,
            supplier=self.supplier,
            treasury_account=self.cash_a,
            payment_date=self.today,
            amount=Decimal("10000"),
            allocations=[{"invoice": self.purchase_invoice.pk, "amount": Decimal("10000")}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch_a,
            customer=self.customer,
            treasury_account=self.cash_a,
            receipt_date=self.today,
            amount=Decimal("10000"),
            allocations=[{"invoice": self.sales_invoice.pk, "amount": Decimal("10000")}],
            created_by=self.user,
        )
        self.assertEqual(payment.allocations.get().invoice_id, self.purchase_invoice.pk)
        self.assertEqual(receipt.allocations.get().invoice_id, self.sales_invoice.pk)
