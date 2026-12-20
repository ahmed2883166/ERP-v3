"""مراجعة 14/12 — الدفعة 5: الشيكات.

- رقم الشيك فريد على مستوى الشركة والنوع والبنك، لا على مستوى الشركة
  وحدها: رقمان متطابقان من بنكين مختلفين شيكان مختلفان فعلًا.
- الشيك المرتد يُقدَّم من جديد (إيداع ثم تحصيل) — كان مقفولًا نهائيًا.
- ترتيب التواريخ: لا إيداع لشيك صادر، ولا تحصيل قبل الإصدار، ولا صرف
  شيك صادر قبل استحقاقه.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import (
    bounce_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
)
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeBatch5Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل شيكات", opening_balance=Decimal("5000")
        )
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد شيكات", opening_balance=Decimal("5000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _cheque(
        self, *, kind=Cheque.Kind.RECEIVED, number="B5-1", bank_name="بنك مصر", issue_days_ago=0, due_in_days=30
    ):
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name=bank_name,
            amount=Decimal("300"),
            issue_date=self.today - datetime.timedelta(days=issue_days_ago),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    # -- (1) رقم الشيك ---------------------------------------------------------
    def test_same_number_from_two_different_banks_is_allowed(self):
        first = self._cheque(number="123456", bank_name="بنك مصر")
        second = self._cheque(number="123456", bank_name="البنك الأهلي")
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(Cheque.objects.filter(company=self.company, cheque_number="123456").count(), 2)

    def test_same_number_same_bank_is_still_rejected(self):
        self._cheque(number="777", bank_name="بنك مصر")
        with self.assertRaisesMessage(ValueError, "رقم الشيك مكرر"):
            self._cheque(number="777", bank_name="بنك مصر")

    def test_database_constraint_covers_bank(self):
        # القيد في القاعدة نفسه (لا فحص الخدمة وحده): إنشاء مباشر بنفس
        # الشركة والنوع والبنك والرقم يُرفض بـIntegrityError.
        self._cheque(number="888", bank_name="بنك القاهرة")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Cheque.objects.create(
                company=self.company,
                kind=Cheque.Kind.RECEIVED,
                cheque_number="888",
                bank_name="بنك القاهرة",
                amount=Decimal("300"),
                issue_date=self.today,
                due_date=self.today,
                customer=self.customer,
            )

    # -- (1) الشيك المرتد يُقدَّم من جديد --------------------------------------
    def test_bounced_cheque_can_be_deposited_and_cleared_again(self):
        cheque = self._cheque(number="B-RE")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)

        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNotNone(cheque.journal_entry_id)

    def test_bounced_cheque_cannot_be_cleared_without_deposit_step(self):
        # L-007: كان التحصيل من BOUNCED مباشرةً يمرّ فيتخطى الإيداع الثاني
        # (الشيك الوارد يُقدَّم للبنك بورقة، والتحصيل بلا تقديم يترك
        # deposit_date قديمًا). المسار المشروع يبقى مفتوحًا ومقاسًا في
        # الاختبار السابق (إيداع ثانٍ ثم تحصيل) — الباب لم يُقفل.
        cheque = self._cheque(number="B-RE2")
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        with self.assertRaisesMessage(ValueError, "إيداع ثانٍ"):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

    # -- (2) الإيداع للشيكات الواردة فقط --------------------------------------
    def test_issued_cheque_cannot_be_deposited_for_collection(self):
        cheque = self._cheque(kind=Cheque.Kind.ISSUED, number="I-1")
        with self.assertRaisesMessage(ValueError, "الشيك الصادر"):
            deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)

    # -- (2) ترتيب التواريخ ----------------------------------------------------
    def test_cannot_clear_before_issue_date(self):
        cheque = self._cheque(number="B-D1", issue_days_ago=0)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ إصدار الشيك"):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today - datetime.timedelta(days=1),
            )

    def test_issued_cheque_cannot_be_paid_before_its_due_date(self):
        cheque = self._cheque(kind=Cheque.Kind.ISSUED, number="I-2", due_in_days=10)
        with self.assertRaisesMessage(ValueError, "قبل تاريخ استحقاقه"):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)

    def test_received_cheque_may_be_collected_before_due_date(self):
        cheque = self._cheque(number="B-D2", due_in_days=10)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
