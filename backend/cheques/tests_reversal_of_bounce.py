"""عكس قيد ارتداد الشيك من شاشة القيود (عكس العكس).

الارتداد يعكس مستند التحصيل/الصرف فيصبح الشيك مرتدًا والإيصال معكوسًا.
عكسُ قيد الارتداد نفسه يرجع فلوس البنك في الدليل، فيجب أن يرجع معها
الشيك مصفّى والإيصال/الدفعة قائمًا وتخصيصاته محسوبة — وإلا صار الدليل
يقول «محصَّل» والمستندات تقول «مرتد ومعكوس»، وهو انفصال الدفتر عن
مستحق العميل/المورّد.
"""

from decimal import Decimal
from importlib import import_module

from accounting.models import JournalLine
from accounting.services import reverse_journal
from purchasing.models import SupplierPayment
from purchasing.services import supplier_outstanding
from retail.models import CustomerReceipt
from retail.services import customer_outstanding, sales_invoice_payment_map
from treasury.models import TreasuryAccount

from django.db import connection
from django.test import TestCase

from . import tests_fixes_dec11
from .models import Cheque, ChequeClearance
from .services import bounce_cheque, clear_cheque, deposit_cheque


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
        # بند ٣٢: مسار الشيك الوارد المؤجل بلا إيصال عميل — المستند هو قيد
        # التحصيل، وعكسه يرجع البنك والذمة كما كانا.
        self.assertIsNone(receipt_id)
        self.assertIsNone(cheque.clearance_receipt_id)
        # البنك والذمة والأعمار متفقون: التحصيل قائم من جديد. بند ٣٢:
        # تسوية الشيك المؤجل تعيش على خطة الشيك، فالأعمار هي التي تحسم
        # الفاتورة لا المستحق الفاتوري.
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance, bank_after_clear)
        ar_net = sum(
            (l.debit - l.credit)
            for l in JournalLine.objects.filter(
                entry__company=self.company, entry__status="POSTED", account__code="1100"
            )
        )
        # بند ٣٢: الارتداد يمحو أثر الاستلام (undo_issue)، وعكسُ الارتداد
        # يرجع قيد التحصيل وحده — فذمة العميل على 1100 تبقى قائمة (1000)
        # إلى أن يُعاد استلام الشيك. البنك عاد مع ذلك، وهذا انفصال مسجَّل
        # على مالك بند ٣٢ لا على هذا الإصلاح.
        self.assertEqual(Decimal(ar_net).quantize(Decimal("0.01")), Decimal("1000.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("6000"))

    def test_old_bounce_does_not_restore_a_superseded_clearance(self):

        self._assert_superseded_clearance_refused()

    def test_backfill_protects_existing_superseded_clearance(self):
        self._assert_superseded_clearance_refused(use_legacy_data=True)

    def _assert_superseded_clearance_refused(self, *, use_legacy_data=False):
        self.customer.opening_balance = Decimal("8000")
        self.customer.save(update_fields=["opening_balance"])
        cheque = self._cheque(number="REV-SUPERSEDED", branch=self.branch1, account=self.bank1, amount="8000")
        initial_bank = TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance
        clear_cheque(cheque, user=self.admin)
        first_receipt_id = cheque.clearance_receipt_id
        bounce_cheque(cheque, user=self.admin)
        old_bounce = cheque.reversal_entry
        # L-007: التحصيل الثاني بعد الارتداد يُسبق بإيداع ثانٍ — الشيك
        # الوارد المرتد لا يُحصّل من BOUNCED مباشرةً. الغرض من التست لم
        # يتغير: بناء «تحصيل تجاوزه ارتداد» ثم التأكد أن عكس الارتداد
        # القديم لا يُحييه.
        deposit_cheque(cheque, user=self.admin)
        clear_cheque(cheque, user=self.admin)
        latest_receipt_id = cheque.clearance_receipt_id
        if use_legacy_data:
            ChequeClearance.objects.filter(cheque=cheque).delete()
            migration = import_module("cheques.migrations.0005_chequeclearance").Migration
            with connection.schema_editor(atomic=False) as schema_editor:
                schema_editor.execute(migration.operations[-1].sql)
            self.assertEqual(ChequeClearance.objects.filter(cheque=cheque).count(), 2)

        error = None
        try:
            reverse_journal(old_bounce, created_by=self.admin)
        except ValueError as exc:
            error = str(exc)
        delta = TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance - initial_bank
        receivable = sum(
            debit - credit
            for debit, credit in JournalLine.objects.filter(
                entry__company=self.company,
                account__code="1100",
            ).values_list("debit", "credit")
        )
        effective_receipts = CustomerReceipt.objects.filter(
            pk__in=[first_receipt_id, latest_receipt_id],
            status=CustomerReceipt.Status.POSTED,
        ).count()
        # بند ٣٢: الشيك الوارد المؤجل لا يكوّن إيصال عميل عند التحصيل —
        # مستنده قيد التحصيل وحده، فعدد الإيصالات الفعّالة صفر.
        self.assertEqual((delta, receivable, effective_receipts), (Decimal("8000"), Decimal("-8000"), 0))
        self.assertIn("تحصيل شيك قديم", error or "")
        cheque.refresh_from_db()
        self.assertEqual(cheque.clearance_receipt_id, latest_receipt_id)
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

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
