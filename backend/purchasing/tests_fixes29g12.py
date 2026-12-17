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
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch_a, cls.user = make_company()
        cls.branch_b = Branch.objects.create(company=cls.company, name="الفرع ب")
        cls.today = datetime.date.today()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash_b = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch_b,
            name="خزينة الفرع ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
        )
        cls.cash_a = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch_a,
            name="خزينة الفرع أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
        )
        cls.purchase_invoice = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch_a,
            supplier=cls.supplier,
            number="PI-G12-A",
            invoice_date=cls.today,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("10000"),
        )
        cls.sales_invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch_a,
            customer=cls.customer,
            number="SI-G12-A",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("10000"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch_b.refresh_from_db()
        self.cash_a.refresh_from_db()
        self.cash_b.refresh_from_db()
        self.customer.refresh_from_db()
        self.supplier.refresh_from_db()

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
