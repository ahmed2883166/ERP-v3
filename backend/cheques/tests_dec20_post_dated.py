"""بند 44: الشيك الصادر المؤجل بتاريخ مستقبلي — قيد عند الإصدار.

المرجع: قرار المراجعة — مدين 2000 المورد / دائن 2105 «شيكات صادرة مستحقة»
عند الإصدار، ومدين 2105 / دائن البنك عند التحصيل، والمفتاح
post_dated_cheques_enabled يحكم السلوك (مقفول = السلوك القديم بالحرف).
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings

from accounting.models import JournalEntry, JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account, post_journal
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, cancel_cheque, clear_cheque, create_cheque

INTERIM = "2105"


class PostDatedIssuedChequeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from purchasing.models import PurchaseInvoice

        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        # التحصيل يقع في تاريخ الاستحقاق (اليوم + ٣٠)، وقد يقع في السنة
        # التالية: بلا فترة محاسبية مغطية يرفض post_journal القيد
        # («لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ»).
        from core.services import create_fiscal_year

        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company,
            name="مورّد الشيك المؤجل",
            opening_balance=Decimal("0"),
        )
        post_journal(
            company=cls.company,
            entry_date=datetime.date.today(),
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(cls.company, "1200"), "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "2000"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            created_by=cls.user,
        )
        PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            number="PI-PD-1",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=datetime.date.today(),
            total=Decimal("5000"),
            subtotal=Decimal("5000"),
        )

    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _bank_balance(self):
        self.bank.refresh_from_db()
        return self.bank.current_balance

    def _post_dated(self, amount="1000", number="PD-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def test_issue_posts_interim_entry_and_leaves_bank_untouched(self):
        cheque = self._post_dated()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        self.assertIsNotNone(cheque.post_dated_interim_entry_id)
        # ذمة المورد نزلت (مدين 2000)، والوسيط دائن، والبنك كما كان.
        self.assertEqual(self._balance("2000"), Decimal("-4000"))
        self.assertEqual(self._balance(INTERIM), Decimal("-1000"))
        self.assertEqual(self._bank_balance(), Decimal("10000"))

    def test_clearance_closes_interim_and_hits_bank(self):
        cheque = self._post_dated()
        due = self.today + datetime.timedelta(days=30)
        # «النهاردة» يتحرك لتاريخ الاستحقاق: التحصيل بتاريخ مستقبلي مرفوض،
        # وصرف شيك صادر قبل استحقاقه مرفوض كذلك.
        with override_settings(TEST_TODAY=due):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        self.assertEqual(self._bank_balance(), Decimal("9000"))
        self.assertEqual(self._balance("2000"), Decimal("-4000"))

    def test_bounce_after_clearance_leaves_no_residue(self):
        cheque = self._post_dated(number="PD-4")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        # الارتداد: عكس التصفية (2105 يرجع دائنًا) ثم محو أثر الإصدار —
        # لو الاتنين اتنفذوا على نفس القيد كان 2105 اتنقل لمدين بالمبلغ.
        with override_settings(TEST_TODAY=due + datetime.timedelta(days=1)):
            bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ", bounce_date=due + datetime.timedelta(days=1))
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        self.assertEqual(self._balance("2000"), Decimal("-5000"))
        self.assertEqual(self._bank_balance(), Decimal("10000"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        self.assertIsNone(cheque.post_dated_interim_entry_id)

    def test_flag_off_keeps_old_behaviour(self):
        self.company.post_dated_cheques_enabled = False
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        before = JournalEntry.objects.filter(company=self.company).count()
        cheque = self._post_dated(number="PD-2")
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)
        self.assertEqual(self._bank_balance(), Decimal("10000"))
        self.assertEqual(self._balance(INTERIM), Decimal("0"))

    def test_cancel_before_clearance_undoes_issue(self):
        cheque = self._post_dated(number="PD-3")
        cancel_cheque(cheque, user=self.user, reason="خطأ في المبلغ")
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        self.assertEqual(self._balance("2000"), Decimal("-5000"))
        self.assertEqual(self._bank_balance(), Decimal("10000"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
