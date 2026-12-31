"""عكس دفعة من سلسلة تحصيل شيك من شاشة المورد (٣١ ديسمبر).

حماية `reverse_supplier_payment` كانت تفحص الشيك الذي يشير إلى الدفعة
**مباشرة** (`clearance_payment_id`) وحده. الشيك الذي حصّل أكثر من دفعة
يحمل آخر مستند فقط، فعكس دفعة سابقة يمر من الحماية ويترك مبلغ التحصيل
وحالة الشيك على غير الواقع: الشيك «محصَّل» بمبلغ لم يعد له مستند.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import SupplierPayment
from purchasing.services import reverse_supplier_payment
from retail.tests import make_company
from treasury.models import TreasuryAccount
from django.test import TestCase


class ChequeChainPaymentReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل سلسلة", opening_balance=Decimal("0")
        )
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد سلسلة", opening_balance=Decimal("10000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك السلسلة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _cheque_cleared_in_two_parts(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            allocate_to_balance=True,
            cheque_number="CH-CHAIN-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=40),
            due_date=self.today - datetime.timedelta(days=1),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("600"))
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        payments = list(SupplierPayment.objects.filter(company=self.company, supplier=self.supplier).order_by("id"))
        return cheque, payments

    def test_cheque_collects_two_payments(self):
        cheque, payments = self._cheque_cleared_in_two_parts()

        self.assertEqual(len(payments), 2, "كل تحصيل جزئي رحّل دفعة مورّد")
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))

    def test_reversing_an_earlier_payment_of_the_chain_is_refused(self):
        cheque, payments = self._cheque_cleared_in_two_parts()
        earlier = payments[0]
        self.assertEqual(cheque.clearance_payment_id, payments[1].pk, "الشيك يشير لآخر مستند فقط")

        with self.assertRaisesMessage(ValueError, "شيك"):
            reverse_supplier_payment(earlier, user=self.user)

        cheque.refresh_from_db()
        earlier.refresh_from_db()
        self.assertEqual(earlier.status, SupplierPayment.Status.POSTED, "الدفعة تبقى قائمة")
        self.assertEqual(cheque.collected_amount, Decimal("1000"), "مبلغ التحصيل يطابق الدفعتين القائمتين")
