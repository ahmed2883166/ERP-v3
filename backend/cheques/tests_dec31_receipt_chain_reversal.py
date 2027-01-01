"""عكس إيصال من سلسلة تحصيل شيك من شاشة العميل (٣١ ديسمبر).

حماية الشيك كانت على جانب دفعات الموردين فقط، ولا شيء يمنع عكس **إيصال
تحصيل** هو مستند شيك قائم (أو أحد مستندات سلسلة تحصيل جزئي): يُعكس القيد
والخزينة والذمم، ويبقى الشيك «محصَّلًا» بمبلغ لم يعد له مستند قائم —
نفس فئة العيب على الجانب المدين.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from django.test import TestCase
from partners.services import create_customer_with_opening
from retail.models import CustomerReceipt
from retail.services import reverse_customer_receipt
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ReceiptChainReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل شيك", opening_balance=Decimal("10000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك التحصيل",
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
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-RC-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=40),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("600"))
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        receipts = list(CustomerReceipt.objects.filter(company=self.company, customer=self.customer).order_by("id"))
        return cheque, receipts

    def test_cheque_collects_two_receipts(self):
        cheque, receipts = self._cheque_cleared_in_two_parts()

        self.assertEqual(len(receipts), 2, "كل تحصيل جزئي رحّل إيصال عميل")
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))

    def test_reversing_an_earlier_receipt_of_the_chain_is_refused(self):
        cheque, receipts = self._cheque_cleared_in_two_parts()
        earlier = receipts[0]
        self.assertEqual(cheque.clearance_receipt_id, receipts[1].pk, "الشيك يشير لآخر مستند فقط")

        with self.assertRaisesMessage(ValueError, "شيك"):
            reverse_customer_receipt(earlier, created_by=self.user)

        cheque.refresh_from_db()
        earlier.refresh_from_db()
        self.assertEqual(earlier.status, CustomerReceipt.Status.POSTED, "الإيصال يبقى قائمًا")
        self.assertEqual(cheque.collected_amount, Decimal("1000"), "مبلغ التحصيل يطابق الإيصالين القائمين")
