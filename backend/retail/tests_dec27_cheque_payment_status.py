"""حالة سداد الفاتورة بعد شيك وارد (٢٧ كانون الأول ٢٠٢٦).

الشيك الوارد سدادٌ للعميل بقيد مباشر بلا إيصال: المؤجل عند استلامه، والعادي
عند إيداعه للتحصيل. `invoice_remaining_for_allocation` كان يقرأ تسويات
الشيكات من `_post_dated_received_settlements` فيعدّ الفاتورة مسدَّدة، بينما
`sales_invoice_payment_map` (مصدر `payment_status` و`paid_amount` على الشاشة
والتقارير) لا يعرف الشيكات إطلاقًا، فتُعرض الفاتورة المغطاة بشيك كامل
«غير مدفوعة» بمتبقٍّ كامل. هنا يُوحَّد المصدر: الشيكات تدخل الخريطة نفسها،
فتتفق الشاشة مع منطق التوزيع في الحالات الست: كامل، جزئي، عدة فواتير،
مؤجل لم يُحصَّل، ارتداد، وشيك مع إيصال على الفاتورة نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from cheques.services import bounce_cheque, clear_cheque, create_cheque
from partners.models import Customer
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    compute_invoice_totals,
    create_customer_receipt,
    invoice_remaining_for_allocation,
    post_sales_invoice,
    sales_invoice_payment_map,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class ChequePaymentStatusTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WS",
            name="مخزن",
            is_active=True,
            is_default=True,
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="S1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("1000"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
        )

    def make_invoice(self, customer, number, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
        )
        invoice.refresh_from_db()
        compute_invoice_totals(invoice)
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice)
        invoice.refresh_from_db()
        return invoice

    def make_cheque(self, customer, number, amount, allocations, due_date=None):
        return create_cheque(
            company=self.company,
            kind="RECEIVED",
            cheque_number=number,
            bank_name="بنك",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=due_date or self.today,
            customer=customer,
            branch=self.branch,
            created_by=self.user,
            treasury_account=self.bank,
            allocations=allocations,
        )

    def payment(self, customer, invoices):
        return sales_invoice_payment_map(self.company, invoices)

    def assert_matches_allocation_logic(self, customer, invoices, expected_remaining):
        """الشاشة والتوزيع على رقم واحد: المتبقي في الخريطة = متبقي التوزيع."""
        payment_map = self.payment(customer, invoices)
        for invoice, remaining in zip(invoices, expected_remaining, strict=True):
            with self.subTest(invoice=invoice.number):
                self.assertEqual(payment_map[invoice.pk]["remaining_amount"], Decimal(remaining))
                self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal(remaining))

    def test_full_cheque_marks_invoice_paid(self):
        customer = Customer.objects.create(company=self.company, name="عميل كامل")
        invoice = self.make_invoice(customer, "K-1", "1000")
        self.make_cheque(customer, "CH-1", "1000", [{"invoice": invoice.pk, "amount": Decimal("1000")}])
        row = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "paid")
        self.assertEqual(row["paid_amount"], Decimal("1000.00"))
        self.assertEqual(row["remaining_amount"], Decimal("0.00"))
        self.assert_matches_allocation_logic(customer, [invoice], ["0.00"])

    def test_partial_cheque_marks_invoice_partial(self):
        customer = Customer.objects.create(company=self.company, name="عميل جزئي")
        invoice = self.make_invoice(customer, "K-2", "500")
        self.make_cheque(customer, "CH-2", "200", [{"invoice": invoice.pk, "amount": Decimal("200")}])
        row = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "partial")
        self.assertEqual(row["paid_amount"], Decimal("200.00"))
        self.assertEqual(row["remaining_amount"], Decimal("300.00"))
        self.assert_matches_allocation_logic(customer, [invoice], ["300.00"])

    def test_one_cheque_covers_several_invoices(self):
        customer = Customer.objects.create(company=self.company, name="عميل متعدد")
        first = self.make_invoice(customer, "K-3A", "1000")
        second = self.make_invoice(customer, "K-3B", "500")
        self.make_cheque(
            customer,
            "CH-3",
            "1200",
            [
                {"invoice": first.pk, "amount": Decimal("1000")},
                {"invoice": second.pk, "amount": Decimal("200")},
            ],
        )
        payment_map = self.payment(customer, [first, second])
        self.assertEqual(payment_map[first.pk]["payment_status"], "paid")
        self.assertEqual(payment_map[first.pk]["remaining_amount"], Decimal("0.00"))
        self.assertEqual(payment_map[second.pk]["payment_status"], "partial")
        self.assertEqual(payment_map[second.pk]["paid_amount"], Decimal("200.00"))
        self.assertEqual(payment_map[second.pk]["remaining_amount"], Decimal("300.00"))
        self.assert_matches_allocation_logic(customer, [first, second], ["0.00", "300.00"])

    def test_post_dated_cheque_not_yet_collected_settles_invoice(self):
        """المؤجل المستلَم سدادٌ بقيد الاستلام ولو لم يُحصَّل بعد."""
        customer = Customer.objects.create(company=self.company, name="عميل مؤجل")
        invoice = self.make_invoice(customer, "K-4", "700")
        self.make_cheque(
            customer,
            "CH-4",
            "700",
            [{"invoice": invoice.pk, "amount": Decimal("700")}],
            due_date=self.today + datetime.timedelta(days=30),
        )
        row = self.payment(customer, [invoice])[invoice.pk]
        # الحالة تبقى «مدفوعة»: استلام الشيك ينقل الذمة من الفاتورة إلى الشيك.
        self.assertEqual(row["payment_status"], "paid")
        self.assertEqual(row["remaining_amount"], Decimal("0.00"))
        # لكن النقد لم يدخل: وسم صريح بالشيك وتاريخ استحقاقه.
        self.assertEqual(row["pending_cheque_amount"], Decimal("700.00"))
        self.assertEqual(len(row["pending_cheques"]), 1)
        self.assertEqual(row["pending_cheques"][0]["number"], "CH-4")
        self.assertTrue(row["pending_cheques"][0]["due_date"])
        self.assert_matches_allocation_logic(customer, [invoice], ["0.00"])

    def test_pending_cheque_flag_disappears_after_collection(self):
        """بعد التحصيل: الفاتورة مدفوعة بلا وسم — النقد وصل."""
        customer = Customer.objects.create(company=self.company, name="عميل تحصيل")
        invoice = self.make_invoice(customer, "K-8", "700")
        cheque = self.make_cheque(
            customer,
            "CH-8",
            "700",
            [{"invoice": invoice.pk, "amount": Decimal("700")}],
            due_date=self.today + datetime.timedelta(days=10),
        )
        before = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(before["payment_status"], "paid")
        self.assertEqual(before["pending_cheque_amount"], Decimal("700.00"))
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, active_branch=self.branch)
        after = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(after["payment_status"], "paid")
        self.assertEqual(after["pending_cheque_amount"], Decimal("0.00"))
        self.assertEqual(after["pending_cheques"], [])
        self.assert_matches_allocation_logic(customer, [invoice], ["0.00"])

    def test_bounced_cheque_restores_invoice_remaining(self):
        customer = Customer.objects.create(company=self.company, name="عميل ارتداد")
        invoice = self.make_invoice(customer, "K-5", "400")
        cheque = self.make_cheque(customer, "CH-5", "400", [{"invoice": invoice.pk, "amount": Decimal("400")}])
        self.assertEqual(self.payment(customer, [invoice])[invoice.pk]["payment_status"], "paid")
        bounce_cheque(cheque, user=self.user, active_branch=self.branch, reason="ارتداد")
        row = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "unpaid")
        self.assertEqual(row["paid_amount"], Decimal("0.00"))
        self.assertEqual(row["remaining_amount"], Decimal("400.00"))
        # المرتد ليس نقدًا ولم يعد سدادًا: لا وسم «تحت التحصيل» كذلك.
        self.assertEqual(row["pending_cheque_amount"], Decimal("0.00"))
        self.assertEqual(row["pending_cheques"], [])
        self.assert_matches_allocation_logic(customer, [invoice], ["400.00"])

    def test_cash_receipt_and_allocation_logic_agree(self):
        """النقدية على نفس المصدر: سند قبض نقدي مخصَّص على فاتورة."""
        customer = Customer.objects.create(company=self.company, name="عميل نقدي")
        invoice = self.make_invoice(customer, "K-7", "1000")
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=cash,
            amount=Decimal("400"),
            receipt_date=self.today,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("400")}],
        )
        row = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "partial")
        self.assertEqual(row["paid_amount"], Decimal("400.00"))
        self.assertEqual(row["remaining_amount"], Decimal("600.00"))
        self.assert_matches_allocation_logic(customer, [invoice], ["600.00"])

    def test_cheque_with_receipt_on_same_invoice(self):
        customer = Customer.objects.create(company=self.company, name="عميل شيك وإيصال")
        invoice = self.make_invoice(customer, "K-6", "1000")
        self.make_cheque(customer, "CH-6", "600", [{"invoice": invoice.pk, "amount": Decimal("600")}])
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("400"),
            receipt_date=self.today,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("400")}],
        )
        row = self.payment(customer, [invoice])[invoice.pk]
        self.assertEqual(row["payment_status"], "paid")
        self.assertEqual(row["paid_amount"], Decimal("1000.00"))
        self.assertEqual(row["remaining_amount"], Decimal("0.00"))
        self.assert_matches_allocation_logic(customer, [invoice], ["0.00"])
