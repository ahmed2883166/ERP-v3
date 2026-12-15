"""عكس قيد ارتداد الشيك من شاشة القيود (عكس العكس).

الارتداد يعكس مستند التحصيل/الصرف فيصبح الشيك مرتدًا والإيصال معكوسًا.
عكسُ قيد الارتداد نفسه يرجع فلوس البنك في الدليل، فيجب أن يرجع معها
الشيك مصفّى والإيصال/الدفعة قائمًا وتخصيصاته محسوبة — وإلا صار الدليل
يقول «محصَّل» والمستندات تقول «مرتد ومعكوس»، وهو انفصال الدفتر عن
مستحق العميل/المورّد.
"""

from decimal import Decimal

from accounting.services import reverse_journal
from purchasing.models import SupplierPayment
from purchasing.services import supplier_outstanding
from retail.models import CustomerReceipt
from retail.services import customer_outstanding, sales_invoice_payment_map
from treasury.models import TreasuryAccount

from django.test import TestCase

from . import tests_fixes_dec11
from .models import Cheque
from .services import bounce_cheque, clear_cheque


class ChequeBounceReversalTests(TestCase):
    """يعيد استخدام تهيئة إصلاحات 11 ديسمبر بلا إعادة تشغيل اختباراتها."""

    def setUp(self):
        tests_fixes_dec11.ChequeFixTests.setUp(self)

    _bank = tests_fixes_dec11.ChequeFixTests._bank
    _cheque = tests_fixes_dec11.ChequeFixTests._cheque
    _sales_invoice = tests_fixes_dec11.ChequeFixTests._sales_invoice

    def test_reversing_bounce_restores_cleared_cheque_and_customer_receipt(self):
        invoice = self._sales_invoice("SI-REV-1")
        cheque = self._cheque(number="REV-1", branch=self.branch1, account=self.bank1)
        clear_cheque(cheque, user=self.admin, allocations=[{"invoice": invoice.pk, "amount": "1000"}])
        bank_after_clear = TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance
        receipt_id = cheque.clearance_receipt_id

        bounce_cheque(cheque, user=self.admin)
        cheque.refresh_from_db()
        reversal = cheque.reversal_entry
        self.assertIsNotNone(reversal)

        reverse_journal(reversal, created_by=self.admin)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNone(cheque.reversal_entry_id)
        receipt = CustomerReceipt.objects.get(pk=receipt_id)
        self.assertEqual(receipt.status, CustomerReceipt.Status.POSTED)
        self.assertIsNone(receipt.reversal_entry_id)
        # البنك والذمة ورصيد الفاتورة متفقون: التحصيل قائم من جديد.
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance, bank_after_clear)
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("5000"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"], Decimal("0")
        )

    def test_reversing_bounce_restores_cleared_cheque_and_supplier_payment(self):
        cheque = self._cheque(
            number="REV-2", kind=Cheque.Kind.ISSUED, branch=self.branch1, account=self.bank1, due_in_days=0
        )
        clear_cheque(cheque, user=self.admin)
        payment_id = cheque.clearance_payment_id
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2000"))

        bounce_cheque(cheque, user=self.admin)
        cheque.refresh_from_db()
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("3000"))

        reverse_journal(cheque.reversal_entry, created_by=self.admin)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        payment = SupplierPayment.objects.get(pk=payment_id)
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertIsNone(payment.reversal_entry_id)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2000"))
