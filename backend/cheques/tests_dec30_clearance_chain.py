"""عكس التحصيلات المتتالية على الشيك — كل عكس يردّ مستنده هو (بلاغ أحمد).

شيك محصَّل على ثلاث دفعات (٣٠٠ + ٣٠٠ + ٤٠٠) يُعكس جزءًا جزءًا من الأحدث:
- كل عكس يردّ مبلغ آخر تحصيل سارٍ وحده، لا المبلغ المعكوس قبله.
- `clearance_receipt_id` / `clearance_payment_id` يعودان لمستند التحصيل
  السابق الساري، فلا يعكس العكس التالي الإيصال المعكوس نفسه.
- الحالة PARTIAL مع تاريخ آخر تحصيل سليم، ثم الحالة الأصلية عند عكس الكل.
- بعد كل خطوة: ذمة العميل ١١٠٠، ذمة المورّد ٢٠٠٠ (شيك صادر)، رصيد البنك
  ١٠١٠، ومجموع التخصيصات — كلهم على الأرقام الصحيحة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque, reverse_cheque_clearance
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PaymentAllocation, SupplierPayment
from retail.costing import receive_stock
from retail.models import CustomerReceipt, Product, ReceiptAllocation, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ClearanceChainBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل سلسلة عكس", opening_balance=0)
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد سلسلة عكس", opening_balance=Decimal("10000")
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف سلسلة عكس",
            sku="RC-CHAIN-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك سلسلة عكس",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="rc-chain",
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-RC-CHAIN",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _receipt_allocations_total(self):
        total = ReceiptAllocation.objects.filter(
            receipt__company=self.company, receipt__status=CustomerReceipt.Status.POSTED
        ).aggregate(sum=Sum("amount"))["sum"]
        return (total or Decimal("0")).quantize(Decimal("0.01"))

    def _payment_allocations_total(self):
        total = PaymentAllocation.objects.filter(
            payment__company=self.company, payment__status=SupplierPayment.Status.POSTED
        ).aggregate(sum=Sum("amount"))["sum"]
        return (total or Decimal("0")).quantize(Decimal("0.01"))

    def _received_cheque(self, number="RC-CHAIN-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _issued_cheque(self, number="CH-CHAIN-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            allocate_to_balance=False,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today - datetime.timedelta(days=1),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )


class ReceivedClearanceChainTests(ClearanceChainBase):
    def test_each_reversal_reverses_its_own_receipt(self):
        cheque = self._received_cheque()
        for part in (Decimal("300"), Decimal("300"), Decimal("400")):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today,
                amount=part,
                allocations=[{"invoice": self.invoice.pk, "amount": part}],
            )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self._gl("1010"), Decimal("1000.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertEqual(self._receipt_allocations_total(), Decimal("1000.00"))
        receipt_1, receipt_2, receipt_3 = (
            CustomerReceipt.objects.filter(company=self.company).order_by("pk").values_list("pk", flat=True)
        )
        self.assertEqual(cheque.clearance_receipt_id, receipt_3)

        # العكس الأول: آخر تحصيل (٤٠٠) وحده، والمستند يعود لإيصال الـ٣٠٠.
        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٤٠٠", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("600"))
        self.assertEqual(cheque.cleared_date, self.today)
        self.assertEqual(cheque.clearance_receipt_id, receipt_2)
        self.assertEqual(self._gl("1010"), Decimal("600.00"))
        self.assertEqual(self._gl("1100"), Decimal("400.00"))
        self.assertEqual(self._receipt_allocations_total(), Decimal("600.00"))
        self.assertEqual(CustomerReceipt.objects.get(pk=receipt_3).status, CustomerReceipt.Status.REVERSED)

        # العكس الثاني: ٣٠٠ الثانية، والمستند يعود لإيصال الـ٣٠٠ الأولى.
        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٣٠٠ ثانية", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("300"))
        self.assertEqual(cheque.clearance_receipt_id, receipt_1)
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        self.assertEqual(self._gl("1100"), Decimal("700.00"))
        self.assertEqual(self._receipt_allocations_total(), Decimal("300.00"))

        # العكس الثالث: ٣٠٠ الأولى — لا تحصيل سارٍ، فالشيك يعود كما كان.
        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٣٠٠ أولى", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)
        self.assertEqual(cheque.collected_amount, Decimal("0"))
        self.assertIsNone(cheque.cleared_date)
        self.assertIsNone(cheque.clearance_receipt_id)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("1000.00"))
        self.assertEqual(self._receipt_allocations_total(), Decimal("0.00"))
        self.assertEqual(
            CustomerReceipt.objects.filter(company=self.company, status=CustomerReceipt.Status.REVERSED).count(), 3
        )


class IssuedClearanceChainTests(ClearanceChainBase):
    def test_each_reversal_reverses_its_own_payment(self):
        cheque = self._issued_cheque()
        for part in (Decimal("300"), Decimal("300"), Decimal("400")):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today,
                amount=part,
                confirm_negative_treasury=True,
            )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self._gl("1010"), Decimal("-1000.00"))
        self.assertEqual(self._gl("2000"), Decimal("-9000.00"))
        payment_1, payment_2, payment_3 = (
            SupplierPayment.objects.filter(company=self.company).order_by("pk").values_list("pk", flat=True)
        )
        self.assertEqual(cheque.clearance_payment_id, payment_3)

        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٤٠٠", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("600"))
        self.assertEqual(cheque.clearance_payment_id, payment_2)
        self.assertEqual(self._gl("1010"), Decimal("-600.00"))
        self.assertEqual(self._gl("2000"), Decimal("-9400.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٣٠٠ ثانية", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("300"))
        self.assertEqual(cheque.clearance_payment_id, payment_1)
        self.assertEqual(self._gl("1010"), Decimal("-300.00"))
        self.assertEqual(self._gl("2000"), Decimal("-9700.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح ٣٠٠ أولى", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)
        self.assertEqual(cheque.collected_amount, Decimal("0"))
        self.assertIsNone(cheque.clearance_payment_id)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("2000"), Decimal("-10000.00"))
        self.assertEqual(
            SupplierPayment.objects.filter(company=self.company, status=SupplierPayment.Status.REVERSED).count(), 3
        )
