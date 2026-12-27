"""شيكات برسم التحصيل — قيد الإيداع، التحصيل، العكس، وحذف المسودة.

الشيك العادي (بلا قيد استلام) كان الإيداع له نقل حالة بلا أثر: ذمة العميل
تبقى مفتوحة حتى التحصيل. الآن الإيداع هو أول أثر محاسبي:

- إيداع: مدين 1130 «شيكات برسم التحصيل» / دائن ذمة الطرف (1100) — بلا أي
  سطر على البنك (الشيك لم يدخل النقد).
- تحصيل: مدين البنك / دائن 1130 — سطر واحد بلا إيصال عميل جديد.
- ارتداد أو سحب إيداع قبل التحصيل: يُعكس قيد الإيداع فترجع الذمة.

وحذف الشيك: المسودة (بلا أي أثر) تُحذف وتُسجَّل في التدقيق، والمستخدم لا يُحذف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account
from audit.models import AuditLog
from cheques.models import Cheque
from cheques.services import (
    bounce_cheque,
    clear_cheque,
    create_cheque,
    delete_cheque,
    deposit_cheque,
    revert_cheque_action,
)
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction


class UnderCollectionAccountingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # المسار العادي: بلا قيد استلام عند الإنشاء (الشيك غير مؤجل أو المفتاح مقفول).
        type(cls.company).objects.filter(pk=cls.company.pk).update(post_dated_cheques_enabled=False)
        cls.company.refresh_from_db()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل شيكات برسم التحصيل", opening_balance=Decimal("300")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الإيداع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _cheque(self, number="UC-27", due_in_days=30, amount="300"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    # -- الإيداع -------------------------------------------------------------
    def test_deposit_posts_single_entry_and_never_touches_the_bank(self):
        cheque = self._cheque()
        # ذمة العميل مدينة بالرصيد الافتتاحي (مدين 1100).
        self.assertEqual(self._gl("1100"), Decimal("300.00"))
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        entry = cheque.under_collection_entry
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = list(entry.lines.all())
        # قيد واحد بسطرين: مدين 1130 / دائن 1100 — ولا سطر على البنك.
        self.assertEqual(len(lines), 2)
        self.assertEqual({line.account.code for line in lines}, {"1130", "1100"})
        by_code = {line.account.code: (line.debit, line.credit) for line in lines}
        self.assertEqual(by_code["1130"], (Decimal("300.00"), Decimal("0.00")))
        self.assertEqual(by_code["1100"], (Decimal("0.00"), Decimal("300.00")))
        # لا حركة خزينة ولا تغيّر في البنك.
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("1130"), Decimal("300.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))

    # -- التحصيل -------------------------------------------------------------
    def test_clearance_debits_bank_and_credits_under_collection_once(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # مدين بنك / دائن 1130 — لا إيصال عميل جديد (الذمة سُدّدت عند الإيداع).
        self.assertIsNone(cheque.clearance_receipt_id)
        by_code = {line.account.code: (line.debit, line.credit) for line in cheque.journal_entry.lines.all()}
        self.assertEqual(by_code["1010"], (Decimal("300.00"), Decimal("0.00")))
        self.assertEqual(by_code["1130"], (Decimal("0.00"), Decimal("300.00")))
        self.assertEqual(self._gl("1130"), Decimal("0.00"))
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        # لا قيد مزدوج: 1100 اتقفل مرة واحدة عند الإيداع ولم يُقيَّد ثانية.
        self.assertEqual(self._gl("1100"), Decimal("0.00"))

    # -- العكس ---------------------------------------------------------------
    def test_bounce_before_clearance_reverses_the_deposit_entry(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        deposit_entry_id = cheque.under_collection_entry_id
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertEqual(JournalEntry.objects.get(pk=deposit_entry_id).status, JournalEntry.Status.REVERSED)
        self.assertEqual(self._gl("1130"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("300.00"))
        self.assertEqual(self._gl("1010"), Decimal("0.00"))

    def test_withdrawing_the_deposit_reverses_the_entry(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        deposit_entry_id = cheque.under_collection_entry_id
        revert_cheque_action(cheque, user=self.user, reason="أُودع في البنك الخطأ", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.deposit_date)
        self.assertEqual(JournalEntry.objects.get(pk=deposit_entry_id).status, JournalEntry.Status.REVERSED)
        self.assertEqual(self._gl("1130"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("300.00"))

    def test_deposit_refuses_when_the_account_is_missing_and_creates_nothing(self):
        """مفيش 1130 ومفيش ربط ⇒ رفض برسالة واضحة، بلا قيد وبلا حساب جديد."""
        from accounting.models import ChartOfAccount

        chart = ChartOfAccount.objects.filter(company=self.company, code="1130")
        chart.delete()
        entries_before = JournalEntry.objects.filter(company=self.company).count()
        cheque = self._cheque(number="NO-ACC")
        with self.assertRaisesMessage(ValueError, "شيكات برسم التحصيل"):
            deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        # المعاملة كلها تراجعت: لا إيداع ولا قيد ولا حساب اتخلق.
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.deposit_date)
        self.assertIsNone(cheque.under_collection_entry_id)
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="1130").exists())
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    # -- الحذف ---------------------------------------------------------------
    def test_draft_cheque_can_be_deleted_and_is_logged(self):
        cheque = self._cheque(number="DRAFT-1")
        cheque_pk = cheque.pk
        delete_cheque(cheque, user=self.user, active_branch=self.branch)
        self.assertFalse(Cheque.objects.filter(pk=cheque_pk).exists())
        log = AuditLog.objects.filter(resource_type="cheque", object_id=cheque_pk, action="delete").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.details.get("cheque_number"), "DRAFT-1")

    def test_delete_reverses_the_creation_entry_for_a_new_company(self):
        """شركة جديدة (المفتاح مشغّل): الحذف يعكس قيد الاستلام ويرجّع الأرصدة."""
        type(self.company).objects.filter(pk=self.company.pk).update(post_dated_cheques_enabled=True)
        self.company.refresh_from_db()
        before = self._gl("1100")
        cheque = self._cheque(number="DRAFT-PD")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        entry_id = cheque.post_dated_receipt_entry_id
        cheque_pk = cheque.pk
        delete_cheque(cheque, user=self.user, active_branch=self.branch)
        self.assertFalse(Cheque.objects.filter(pk=cheque_pk).exists())
        self.assertEqual(JournalEntry.objects.get(pk=entry_id).status, JournalEntry.Status.REVERSED)
        # الأرصدة رجعت كما كانت قبل إنشاء الشيك بالظبط.
        self.assertEqual(self._gl("1100"), before)
        self.assertEqual(self._gl("1120"), Decimal("0.00"))
        log = AuditLog.objects.filter(resource_type="cheque", object_id=cheque_pk, action="delete").first()
        self.assertTrue(log.details.get("creation_entry_reversed"))

    def test_deposited_cheque_cannot_be_deleted(self):
        cheque = self._cheque(number="DEP-1")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        with self.assertRaises(ValueError):
            delete_cheque(cheque, user=self.user, active_branch=self.branch)
        self.assertTrue(Cheque.objects.filter(pk=cheque.pk).exists())

    def test_cleared_cheque_cannot_be_deleted(self):
        cheque = self._cheque(number="CLR-1")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        with self.assertRaises(ValueError):
            delete_cheque(cheque, user=self.user, active_branch=self.branch)
        self.assertTrue(Cheque.objects.filter(pk=cheque.pk).exists())


class DeleteChequeApiTests(TestCase):
    """الحذف من الشاشة: DELETE على الشيك — بصلاحية التعديل، ويرفض المستخدم."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل حذف", opening_balance=Decimal("0"))
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الحذف",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # العميل يُبنى لكل تست: force_authenticate في setUpTestData لا يبقى
        # على العميل المشترك بين التستات فيرد الـendpoint بـ401.
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number="API-DRAFT"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("100"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_delete_endpoint_removes_a_draft(self):
        cheque = self._cheque()
        res = self.client.delete(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Cheque.objects.filter(pk=cheque.pk).exists())

    def test_delete_endpoint_refuses_a_deposited_cheque(self):
        cheque = self._cheque("API-DEP")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        res = self.client.delete(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(Cheque.objects.filter(pk=cheque.pk).exists())
