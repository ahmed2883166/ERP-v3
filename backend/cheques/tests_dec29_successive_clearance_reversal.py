"""عكس تحصيلات شيك جزئية متتالية: كل عكس يعكس الإيصال الصح.

العيب (مراجعة أحمد): `reverse_cheque_clearance` كان يرجّع `journal_entry`
للقيد السابق لكن **لا يرجّع `clearance_receipt_id` / `clearance_payment_id`**،
فيبقى الحقل الرئيسي على المستند المعكوس. عكس الجزء الذي قبله كان يمرّ على
الإيصال نفسه مرة ثانية بدل الإيصال السابق الصحيح.

السلسلة المختبَرة: شيك 1000 → تحصيل 300 + 300 + 400 → عكس 400 ثم 300 ثم
300. بعد كل عكس: ذمة العميل (1100) أو المورد (2000)، رصيد البنك، ولا تخصيص
شبح — كل واحد قبل العكس اللي بعده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque, reverse_cheque_clearance
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import SupplierPayment
from retail.models import CustomerReceipt
from retail.tests import make_company
from treasury.models import TreasuryAccount


class SuccessiveClearanceReversalBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل سلسلة", opening_balance=Decimal("1000")
        )
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد سلسلة", opening_balance=Decimal("1000")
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

    def _cheque(self, number, kind):
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=30),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _net(self, code):
        account = get_account(self.company, code)
        return sum((Decimal(line.debit) - Decimal(line.credit) for line in account.journal_lines.all()), Decimal("0"))

    def _bank_net(self):
        self.bank.refresh_from_db()
        return Decimal(self.bank.current_balance)


class ReceivedChequeChainTests(SuccessiveClearanceReversalBase):
    def test_each_reversal_reverses_its_own_receipt(self):
        cheque = self._cheque("CH-CHAIN-R", Cheque.Kind.RECEIVED)
        for portion in ("300", "300", "400"):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today,
                amount=Decimal(portion),
            )
            cheque.refresh_from_db()
        self.assertEqual(Decimal(cheque.collected_amount), Decimal("1000"))
        receipts = list(CustomerReceipt.objects.filter(company=self.company).order_by("pk"))
        self.assertEqual(len(receipts), 3)
        self.assertEqual(Decimal(self._net("1100")), Decimal("0.00"))

        # عكس ٤٠٠: يرجع الإيصال الثالث، والحقل الرئيسي على الإيصال الثاني.
        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(Decimal(cheque.collected_amount), Decimal("600"))
        self.assertEqual(cheque.clearance_receipt_id, receipts[1].pk, "الحقل الرئيسي بقي على الإيصال المعكوس")
        self.assertEqual(Decimal(self._net("1100")), Decimal("400.00"))
        self.assertEqual(self._bank_net(), Decimal("99600.00"))
        self.assertEqual(
            sum(
                (Decimal(r.amount) for r in CustomerReceipt.objects.filter(company=self.company, status="POSTED")),
                Decimal("0"),
            ),
            Decimal(cheque.collected_amount),
            "إيصال معكوس ما زال محسوبًا (تخصيص شبح)",
        )

        # عكس ٣٠٠: يرجع الإيصال الثاني، والحقل الرئيسي على الأول.
        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(Decimal(cheque.collected_amount), Decimal("300"))
        self.assertEqual(cheque.clearance_receipt_id, receipts[0].pk)
        self.assertEqual(Decimal(self._net("1100")), Decimal("700.00"))
        self.assertEqual(self._bank_net(), Decimal("99300.00"))

        # عكس ٣٠٠ الأخير: الذمة ترجع كاملة ولا إيصال سارٍ.
        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(Decimal(cheque.collected_amount), Decimal("0"))
        self.assertEqual(Decimal(self._net("1100")), Decimal("1000.00"))
        self.assertEqual(self._bank_net(), Decimal("99000.00"))
        self.assertEqual(
            CustomerReceipt.objects.filter(company=self.company, status="POSTED").count(),
            0,
            "كل الإيصالات يجب أن تكون معكوسة",
        )
        self.assertEqual(
            sum(
                (Decimal(r.amount) for r in CustomerReceipt.objects.filter(company=self.company, status="REVERSED")),
                Decimal("0"),
            ),
            Decimal("1000"),
            "مجموع الإيصالات المعكوسة يجب أن يساوي الشيك",
        )


class IssuedChequeChainTests(SuccessiveClearanceReversalBase):
    def test_each_reversal_reverses_its_own_payment(self):
        cheque = self._cheque("CH-CHAIN-I", Cheque.Kind.ISSUED)
        for portion in ("300", "300", "400"):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today,
                amount=Decimal(portion),
            )
            cheque.refresh_from_db()
        payments = list(SupplierPayment.objects.filter(company=self.company).order_by("pk"))
        self.assertEqual(len(payments), 3)
        self.assertEqual(Decimal(self._net("2000")), Decimal("0.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.clearance_payment_id, payments[1].pk)
        self.assertEqual(Decimal(self._net("2000")), Decimal("400.00"))
        self.assertEqual(self._bank_net(), Decimal("99700.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.clearance_payment_id, payments[0].pk)
        self.assertEqual(Decimal(self._net("2000")), Decimal("700.00"))
        self.assertEqual(self._bank_net(), Decimal("99400.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(Decimal(self._net("2000")), Decimal("1000.00"))
        self.assertEqual(self._bank_net(), Decimal("99100.00"))
