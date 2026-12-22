"""إعادة ترحيل إصدار الشيك الصادر المؤجل عند عكس الارتداد — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #١٢ + بند ملحق (فلوس مورّد غير مسددة):

١) `reverse_bounce` كان يمرّر `entry_date=action_date` لفرع الشيك الوارد
   (`ensure_receipt_entry`) وينساه للصادر المؤجل، و`post_dated.post_issue`
   لم يكن فيه معامل تاريخ أصلًا — فيرحّل زوج الإصدار بتاريخ إصدار الشيك
   الأصلي (وقد تكون فترته مقفلة).
٢) الشيك المؤجل يُصفّى عند الاستحقاق ثم يرتد، وعكس الارتداد يقع بعد
   الاستحقاق: `is_post_dated_issued` تصير False فيخرج `post_issue` بلا
   ترحيل — الشيك يعود «محصَّلًا» والمورّد غير مسدَّد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account, post_journal
from cheques import post_dated
from cheques.models import Cheque
from cheques.services import bounce_cheque, clear_cheque, create_cheque, reverse_bounce
from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import PurchaseInvoice, SupplierPayment
from treasury.models import TreasuryAccount


class PostDatedChequeTestBase(TestCase):
    def setUp(self):
        from core.services import create_fiscal_year

        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        create_fiscal_year(self.company, self.today.year + 1)
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.supplier = Supplier.objects.create(
            company=self.company, name="مورّد الشيك المؤجل", opening_balance=Decimal("0")
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            created_by=self.user,
        )
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-PD-BASE",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=self.today,
            total=Decimal("5000"),
            subtotal=Decimal("5000"),
        )

    def _cheque(self, number, issue_date=None):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=issue_date or self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )


class ReissueEntryDateTests(PostDatedChequeTestBase):
    def test_reissue_can_be_dated_on_the_action_date(self):
        """post_issue يقبل تاريخًا صريحًا — وهو ما يمرّره reverse_bounce."""
        cheque = self._cheque("PD-12", issue_date=self.today - datetime.timedelta(days=10))
        post_dated.undo_issue(cheque)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id)

        action_date = self.today - datetime.timedelta(days=5)
        post_dated.post_issue(cheque, user=self.user, branch=self.branch, entry_date=action_date)
        cheque.refresh_from_db()

        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        self.assertEqual(payment.payment_date, action_date)
        self.assertEqual(cheque.post_dated_interim_entry.entry_date, action_date)


class ReverseBounceAfterDueDateTests(PostDatedChequeTestBase):
    def test_reversal_after_due_date_restores_the_supplier_payment(self):
        cheque = self._cheque("PD-13")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        with override_settings(TEST_TODAY=due + datetime.timedelta(days=1)):
            bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        action_date = due + datetime.timedelta(days=5)
        with override_settings(TEST_TODAY=action_date):
            reverse_bounce(cheque, user=self.user, action_date=action_date)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # المورّد مسدَّد فعلًا: دفعة الإصدار أُعيد ترحيلها بتاريخ الإجراء.
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        self.assertEqual(payment.payment_date, action_date)
