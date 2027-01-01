"""M-035 (النصف الثاني): ترحيل قيد يومية مسودة بعد الاعتماد — سيناريو كامل.

`tests_dec18_manual_journal_approval` أثبتت البوابة: المسودة تُنشأ بلا رقم،
والترحيل بلا اعتماد مستقل مرفوض. الملف ده يمشي المسار لآخره ويتحقق من أثر
الترحيل نفسه، وهو اللي ماكانش مغطى:

1. قيد يدوي فوق حد الشركة ⇒ مسودة بلا رقم.
2. اعتماد من مستخدم غير المنشئ.
3. الترحيل ⇒ رقم، حالة POSTED، والقيد يدخل أرصدة الفترة المخزَّنة
   (`AccountPeriodBalance`) بالمدين والدائن الصح.
4. ترحيل تاني لنفس القيد ⇒ مرفوض، والرقم ما بيتغيّرش والقيد ما بيتضاعفش
   في الأرصدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountPeriodBalance, ChartOfAccount, JournalEntry
from approvals.models import FinancialApprovalRequest
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

JOURNALS_URL = "/api/accounting/journals/"
AMOUNT = Decimal("50000")


class ManualJournalPostDraftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.expense = ChartOfAccount.objects.filter(company=cls.company, kind="expense").first()
        cls.liability = ChartOfAccount.objects.filter(company=cls.company, kind="liability").first()
        roles = seed_default_roles(cls.company)
        cls.approver = User.objects.create_user(
            username="post-draft-approver",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.approver, roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    # ---------- أدوات ----------
    def _create_draft(self, amount=AMOUNT):
        payload = {
            "company": self.company.pk,
            "entry_date": str(datetime.date.today()),
            "description": "قيد خصم يدوي مسودة",
            "lines": [
                {"account": self.expense.pk, "debit": str(amount), "credit": "0"},
                {"account": self.liability.pk, "debit": "0", "credit": str(amount)},
            ],
        }
        resp = self.client.post(JOURNALS_URL, payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return JournalEntry.objects.get(pk=resp.data["id"])

    def _approve(self, entry, amount=AMOUNT):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.MANUAL_JOURNAL,
            document_id=entry.pk,
            document_number=entry.display_number,
            requested_amount=Decimal(amount),
            reason="تجاوز حد القيد اليدوي",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.approver,
            approved_by=self.approver,
        )

    def _post(self, entry):
        return self.client.post(f"{JOURNALS_URL}{entry.pk}/post/", {}, format="json")

    def _period_balance(self, account):
        today = datetime.date.today()
        return AccountPeriodBalance.objects.filter(
            company=self.company, account=account, year=today.year, month=today.month
        ).first()

    def _balances(self, account):
        row = self._period_balance(account)
        if row is None:
            return (Decimal("0"), Decimal("0"))
        return (row.debit, row.credit)

    # ---------- السيناريو ----------
    def test_approved_draft_is_posted_numbered_and_enters_period_balances(self):
        entry = self._create_draft()
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)
        self.assertEqual(entry.number, "")
        debit_before, credit_before = self._balances(self.expense)
        self._approve(entry)

        resp = self._post(entry)

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.POSTED)
        self.assertTrue(resp.data["number"])
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertTrue(entry.number)
        # القيد يدخل أرصدة الفترة المخزَّنة — وإلا غاب عن ميزان المراجعة.
        debit_after, _ = self._balances(self.expense)
        _, credit_after = self._balances(self.liability)
        self.assertEqual(debit_after - debit_before, AMOUNT)
        self.assertEqual(credit_after - credit_before, AMOUNT)

    def test_posting_the_same_draft_twice_is_refused_and_balances_do_not_double(self):
        entry = self._create_draft()
        self._approve(entry)
        first = self._post(entry)
        self.assertEqual(first.status_code, 200, first.content)
        entry.refresh_from_db()
        number = entry.number
        debit_before, _ = self._balances(self.expense)

        second = self._post(entry)

        self.assertEqual(second.status_code, 400, second.content)
        entry.refresh_from_db()
        self.assertEqual(entry.number, number)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        debit_after, _ = self._balances(self.expense)
        self.assertEqual(debit_after, debit_before)
