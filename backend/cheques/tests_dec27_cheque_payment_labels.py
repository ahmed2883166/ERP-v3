"""ظهور الشيك باسمه فى كشوف الحساب + تخصيص الإصدار على الفاتورة المربوطة.

المشكلة (بلاغ أحمد): شيك صادر مربوط بفاتورة لا يظهر فى كشف المورد إلا
«دفعة لمورّد» بلا رقم الشيك، والفاتورة قد تُسدَّد على فاتورة أخرى لأن
السند يوزّع FIFO حين لا تغطّى خطة الشيك المبلغ كاملًا.
"""

import datetime
from decimal import Decimal

from cheques.models import Cheque
from cheques.serializers import ChequeSerializer
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening
from procurement.tests import ProcurementBaseTests
from purchasing.services import purchase_invoice_remaining_for_allocation
from reports.services import partner_statement


class ChequeStatementLabelTests(ProcurementBaseTests):
    def setUp(self):
        super().setUp()
        # ProcurementBaseTests.today نص ISO، وcreate_cheque/partner_statement
        # يريدان تاريخًا — نحوّله مرة واحدة هنا.
        self.day = datetime.date.fromisoformat(str(self.today))

    def _issued(self, invoice, amount=None, plan_amount=None, number="CHQ-SUP-1"):
        amount = amount if amount is not None else invoice.total
        plan = None
        if plan_amount is not None:
            plan = [{"invoice": invoice.pk, "amount": str(plan_amount)}]
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(str(amount)),
            issue_date=self.day,
            due_date=self.day + datetime.timedelta(days=10),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            related_invoice_id=invoice.pk,
            allocations=plan,
        )

    def test_issued_cheque_appears_in_supplier_statement_by_its_number(self):
        invoice = self._posted_invoice(qty="2")
        cheque = self._issued(invoice)
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)

        stmt = partner_statement(self.company, "supplier", self.supplier, None, self.day)
        cheque_lines = [line for line in stmt["lines"] if line["doc_type"] == f"شيك صادر رقم {cheque.cheque_number}"]
        self.assertEqual(len(cheque_lines), 1)
        # عمود المرجع يحمل رقم الفاتورة التى سدّدها الشيك.
        self.assertEqual(cheque_lines[0]["number"], invoice.number)
        self.assertEqual(Decimal(stmt["closing_balance"]), Decimal("0.00"))

    def test_partial_plan_allocates_to_the_linked_invoice_not_fifo(self):
        """خطة ناقصة: الشيك يبدأ بالفاتورة المربوطة لا بأقدم فواتير المورّد."""
        older = self._posted_invoice(qty="2")  # فاتورة أقدم مفتوحة
        invoice = self._posted_invoice(qty="2")
        # مبلغ الشيك 60 وخطته على الفاتورة المربوطة 40 فقط (خطة ناقصة).
        cheque = self._issued(invoice, amount="60", plan_amount="40", number="CHQ-SUP-2")
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)

        from purchasing.models import SupplierPayment

        payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        allocated = {row.invoice_id: row.amount for row in payment.allocations.all()}
        self.assertIn(invoice.pk, allocated)
        # الفاتورة المربوطة نقصت فعلًا، والقديمة لم تُقفل بالكامل بدلًا منها.
        self.assertLess(
            purchase_invoice_remaining_for_allocation(self.company, invoice),
            invoice.total,
        )
        self.assertGreater(purchase_invoice_remaining_for_allocation(self.company, older), Decimal("0"))

    def test_received_cheque_appears_in_customer_statement_by_its_number(self):
        type(self.company).objects.filter(pk=self.company.pk).update(post_dated_cheques_enabled=False)
        self.company.refresh_from_db()
        customer = create_customer_with_opening(
            company=self.company, name="عميل شيك وارد", opening_balance=Decimal("500")
        )
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CHQ-CUS-1",
            bank_name="بنك مصر",
            amount=Decimal("200"),
            issue_date=self.day,
            due_date=self.day,
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocate_to_balance=True,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.day)
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.clearance_receipt_id)

        stmt = partner_statement(self.company, "customer", customer, None, self.day)
        self.assertTrue(
            any(line["doc_type"] == f"شيك وارد رقم {cheque.cheque_number}" for line in stmt["lines"]),
            stmt["lines"],
        )


class IssuedChequeWarningTests(ProcurementBaseTests):
    def setUp(self):
        super().setUp()
        self.day = datetime.date.fromisoformat(str(self.today))

    def test_warning_when_post_dated_posting_is_disabled(self):
        type(self.company).objects.filter(pk=self.company.pk).update(post_dated_cheques_enabled=False)
        self.company.refresh_from_db()
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CHQ-WARN-1",
            bank_name="بنك مصر",
            amount=Decimal("100"),
            issue_date=self.day,
            due_date=self.day + datetime.timedelta(days=10),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        cheque.refresh_from_db()
        data = ChequeSerializer(cheque).data
        self.assertFalse(data["post_dated_posting_enabled"])
        self.assertIn("ترحيل الشيكات المؤجلة", data["accounting_warning_ar"])
        self.assertIn("شيك صادر", data["accounting_warning_ar"])

    def test_no_warning_when_posting_enabled(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CHQ-WARN-2",
            bank_name="بنك مصر",
            amount=Decimal("100"),
            issue_date=self.day,
            due_date=self.day + datetime.timedelta(days=10),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        cheque.refresh_from_db()
        data = ChequeSerializer(cheque).data
        self.assertTrue(data["post_dated_posting_enabled"])
        self.assertEqual(data["accounting_warning_ar"], "")
