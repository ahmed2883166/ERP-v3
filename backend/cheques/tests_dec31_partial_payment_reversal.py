"""بند ٥٠ (تقرير المالك، ٣١ ديسمبر): عكس دفعة شيك صادر من شاشة دفعات الموردين.

الحالة المبلَّغ عنها: شيك صادر بـ١٠٠٠ صُرف على ثلاث دفعات (٣٠٠ + ٣٠٠ + ٤٠٠)،
ثم عُكست دفعة الـ٣٠٠ الأولى من شاشة دفعات الموردين — فيُرَدّ البنك و٢٠٠٠،
وتبقى الورقة «مصفّاة» بمحصول ١٠٠٠. الشيك يقصّ على الدفتر: الدفتر يقول ٧٠٠
مصروفة والورقة تقول ١٠٠٠، والفرق ٣٠٠ لا يعرف أحد أين هو.

القرار: مسار الشيك هو المسار الوحيد لعكس تحصيل/صرف شيك. الدفعة مستند ناتج
عن التحصيل لا صاحبه، وحالة الورقة (`collected_amount` والحالة وخط التحصيل)
لا يعرفها إلا مسار الشيك — وهو الذي يردّ فرق الصرف ويعيد خطة التوزيع
ويعالج الشيك المؤجل. فعكس الدفعة من شاشة دفعات الموردين يُرفض ويُوجَّه
المستخدم إلى شاشة الشيك، وهناك يُعكس الجزء المطلوب بعينه في أي ترتيب.

الأرقام في كل خطوة: مبلغ الشيك المحصَّل وحالته، البنك (١٠١٠)، المورد (٢٠٠٠)،
والقيد الساري للشيك — أربعة أرقام تتفق أو لا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque, ChequeClearance
from cheques.services import clear_cheque, create_cheque, reverse_cheque_clearance
from partners.services import create_supplier_with_opening
from purchasing.models import SupplierPayment
from purchasing.services import reverse_supplier_payment
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequePartialPaymentReversalBase(TestCase):
    """شيك صادر بـ١٠٠٠ على مورّد رصيده الافتتاحي ١٠٠٠٠، مُصرف على ٣٠٠/٣٠٠/٤٠٠."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد بند ٥٠", opening_balance=Decimal("10000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك بند ٥٠",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _paid_cheque(self, number="CH-50-1"):
        """شيك صادر مستحق أمس، صُرف على ثلاث دفعات. يعيد (الشيك، الدفعات)."""
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            allocate_to_balance=False,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=5),
            due_date=self.today - datetime.timedelta(days=1),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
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
        payments = list(SupplierPayment.objects.filter(company=self.company).order_by("pk"))
        self.assertEqual(len(payments), 3)
        return cheque, payments

    def _assert_state(self, cheque, *, collected, status, bank, payable):
        """الأربعة معًا: الورقة، والبنك، و٢٠٠٠، والقيد الساري للشيك."""
        cheque.refresh_from_db()
        self.assertEqual(cheque.collected_amount, Decimal(collected))
        self.assertEqual(cheque.status, status)
        self.assertEqual(self._gl("1010"), Decimal(bank))
        self.assertEqual(self._gl("2000"), Decimal(payable))
        # نفس ترتيب الإنتاج (`_live_clearances`): الأحدث تاريخًا ثم الأحدث صفًا،
        # فـ`live[-1]` هو آخر تحصيل سارٍ بعينه لا صفًا بترتيب غير محدد.
        live = [
            row
            for row in ChequeClearance.objects.filter(cheque=cheque)
            .select_related("journal_entry")
            .order_by("journal_entry__entry_date", "id")
            if row.journal_entry.status == JournalEntry.Status.POSTED and not row.journal_entry.reversals.exists()
        ]
        self.assertEqual(
            sum((Decimal(row.amount or 0) for row in live), Decimal("0")),
            Decimal(collected),
            "مجموع التحصيلات السارية على الورقة يجب أن يساوي مبلغها المحصَّل",
        )
        if live:
            self.assertEqual(cheque.journal_entry_id, live[-1].journal_entry_id)
        else:
            self.assertIsNone(cheque.clearance_payment_id)


class PaymentsScreenRefusesChequePaymentsTests(ChequePartialPaymentReversalBase):
    """شاشة دفعات الموردين لا تعكس صرف شيك — أي دفعة، بأي ترتيب."""

    def test_first_partial_payment_is_refused_from_the_payments_screen(self):
        cheque, payments = self._paid_cheque()
        self._assert_state(cheque, collected="1000", status=Cheque.Status.CLEARED, bank="-1000.00", payable="-9000.00")

        with self.assertRaises(ValueError) as raised:
            reverse_supplier_payment(payments[0], user=self.user)
        self.assertIn("شاشة الشيك", str(raised.exception))

        # لا رقم تحرّك: لا بنك ولا ٢٠٠٠ ولا الورقة.
        self._assert_state(cheque, collected="1000", status=Cheque.Status.CLEARED, bank="-1000.00", payable="-9000.00")
        payments[0].refresh_from_db()
        self.assertEqual(payments[0].status, SupplierPayment.Status.POSTED)

    def test_second_and_third_payments_are_refused_in_either_order(self):
        cheque, payments = self._paid_cheque("CH-50-2")
        for index in (1, 2):
            with self.assertRaises(ValueError) as raised:
                reverse_supplier_payment(payments[index], user=self.user)
            self.assertIn("شاشة الشيك", str(raised.exception))
        # وبالترتيب المعاكس كذلك.
        for index in (2, 1):
            with self.assertRaises(ValueError):
                reverse_supplier_payment(payments[index], user=self.user)
        self._assert_state(cheque, collected="1000", status=Cheque.Status.CLEARED, bank="-1000.00", payable="-9000.00")


class ChequePathReversesAnyClearanceTests(ChequePartialPaymentReversalBase):
    """مسار الشيك يعكس الجزء المطلوب بعينه، والشيك يُعاد حسابه من الباقي."""

    def test_reversing_the_first_payment_from_the_cheque_path(self):
        cheque, payments = self._paid_cheque("CH-50-3")
        first = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("300")).order_by("id").first()

        reverse_cheque_clearance(
            cheque,
            user=self.user,
            reason="دفعة الـ٣٠٠ الأولى سُجّلت على شيك آخر",
            action_date=self.today,
            clearance=first,
        )

        # الباقي على الورقة ٧٠٠ (٣٠٠ + ٤٠٠)، والدفعة الأولى وحدها معكوسة.
        self._assert_state(cheque, collected="700", status=Cheque.Status.PARTIAL, bank="-700.00", payable="-9300.00")
        payments[0].refresh_from_db()
        self.assertEqual(payments[0].status, SupplierPayment.Status.REVERSED)
        self.assertEqual(payments[1].status, SupplierPayment.Status.POSTED)
        self.assertEqual(payments[2].status, SupplierPayment.Status.POSTED)

    def test_reversing_the_second_then_the_third_keeps_the_four_figures_agreeing(self):
        cheque, payments = self._paid_cheque("CH-50-4")
        second = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("300")).order_by("id").last()
        third = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("400")).first()

        reverse_cheque_clearance(
            cheque, user=self.user, reason="دفعة الـ٣٠٠ الثانية", action_date=self.today, clearance=second
        )
        self._assert_state(cheque, collected="700", status=Cheque.Status.PARTIAL, bank="-700.00", payable="-9300.00")

        reverse_cheque_clearance(cheque, user=self.user, reason="دفعة الـ٤٠٠", action_date=self.today, clearance=third)
        self._assert_state(cheque, collected="300", status=Cheque.Status.PARTIAL, bank="-300.00", payable="-9700.00")

        # عكس التحصيل الساري الأخير يعيد الورقة كما كانت: صفر مصرفة، ومستحقة.
        remaining = ChequeClearance.objects.filter(cheque=cheque).exclude(journal_entry__status="REVERSED").first()
        reverse_cheque_clearance(cheque, user=self.user, reason="الباقي", action_date=self.today, clearance=remaining)
        self._assert_state(cheque, collected="0", status=Cheque.Status.DUE, bank="0.00", payable="-10000.00")

    def test_a_clearance_already_reversed_cannot_be_reversed_again(self):
        cheque, _ = self._paid_cheque("CH-50-5")
        first = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("300")).order_by("id").first()
        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today, clearance=first)
        with self.assertRaises(ValueError):
            reverse_cheque_clearance(
                cheque, user=self.user, reason="مرة ثانية", action_date=self.today, clearance=first
            )


class ReceivedChequeReceiptReversalTests(ChequePartialPaymentReversalBase):
    """الوجه الوارد: إيصال تحصيل شيك لا يُعكس من شاشة الإيصالات — نفس القاعدة."""

    def _received_cheque(self, number="CH-50-R1"):
        from partners.services import create_customer_with_opening

        customer = create_customer_with_opening(
            company=self.company, name="عميل بند ٥٠", opening_balance=Decimal("10000")
        )
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=5),
            due_date=self.today - datetime.timedelta(days=1),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        for part in (Decimal("300"), Decimal("300"), Decimal("400")):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=part)
            cheque.refresh_from_db()
        return cheque

    def test_receipt_from_a_cheque_is_refused_on_the_receipts_screen(self):
        from retail.models import CustomerReceipt
        from retail.services import reverse_customer_receipt

        cheque = self._received_cheque()
        self._assert_state(cheque, collected="1000", status=Cheque.Status.CLEARED, bank="1000.00", payable="-10000.00")
        receipts = list(CustomerReceipt.objects.filter(company=self.company).order_by("pk"))
        self.assertEqual(len(receipts), 3)
        with self.assertRaises(ValueError) as raised:
            reverse_customer_receipt(receipts[0], created_by=self.user)
        self.assertIn("شاشة الشيك", str(raised.exception))
        self._assert_state(cheque, collected="1000", status=Cheque.Status.CLEARED, bank="1000.00", payable="-10000.00")

    def test_cheque_path_reverses_the_second_then_third_receipt(self):
        from retail.models import CustomerReceipt

        cheque = self._received_cheque("CH-50-R2")
        second = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("300")).order_by("id").last()
        third = ChequeClearance.objects.filter(cheque=cheque, amount=Decimal("400")).first()
        reverse_cheque_clearance(
            cheque, user=self.user, reason="الجزء الثاني", action_date=self.today, clearance=second
        )
        self._assert_state(cheque, collected="700", status=Cheque.Status.PARTIAL, bank="700.00", payable="-10000.00")
        reverse_cheque_clearance(cheque, user=self.user, reason="الجزء الثالث", action_date=self.today, clearance=third)
        self._assert_state(cheque, collected="300", status=Cheque.Status.PARTIAL, bank="300.00", payable="-10000.00")
        self.assertEqual(
            CustomerReceipt.objects.filter(company=self.company, status=CustomerReceipt.Status.REVERSED).count(), 2
        )
