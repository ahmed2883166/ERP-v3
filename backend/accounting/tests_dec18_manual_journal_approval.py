"""M-035 (نصف القيد اليدوي): القيد اليدوي فوق حد الشركة يُحفظ مسودة ويحتاج اعتمادًا.

قبل الإصلاح كان القيد اليدوي يُرحَّل في خطوة واحدة بلا أي بوابة: قيد خصم
يدوي بمبلغ 50,000 يمرّ بيد واحدة. الإصلاح:
- مدين المصروفات/الخصم فوق `Company.manual_journal_approval_threshold`
  (افتراضي 10,000، قابل للتغيير لكل شركة) ⇒ يُحفظ مسودة بلا رقم.
- `POST /api/accounting/journals/{id}/post/` يمرّ ببوابة الاعتماد أولًا
  (طلب معتمد من غير منشئ القيد)، ثم يرقّم ويُرحّل.
- ما دون الحد يُرحَّل مباشرة كما كان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from approvals.models import FinancialApprovalRequest
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

JOURNALS_URL = "/api/accounting/journals/"


class ManualJournalApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.expense = ChartOfAccount.objects.filter(company=cls.company, kind="expense").first()
        cls.liability = ChartOfAccount.objects.filter(company=cls.company, kind="liability").first()
        roles = seed_default_roles(cls.company)
        cls.approver = User.objects.create_user(
            username="journal-approver",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.approver, roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, amount):
        return {
            "company": self.company.pk,
            "entry_date": str(datetime.date.today()),
            "description": "قيد خصم يدوي",
            "lines": [
                {"account": self.expense.pk, "debit": str(amount), "credit": "0"},
                {"account": self.liability.pk, "debit": "0", "credit": str(amount)},
            ],
        }

    def _create(self, amount):
        return self.client.post(JOURNALS_URL, self._payload(amount), format="json")

    def _approval(self, entry, *, amount, approved_by):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.MANUAL_JOURNAL,
            document_id=entry.pk,
            document_number=entry.display_number,
            requested_amount=Decimal(amount),
            reason="تجاوز حد القيد اليدوي",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.approver,
            approved_by=approved_by,
        )

    def test_large_manual_journal_is_saved_as_draft(self):
        resp = self._create("50000")

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.DRAFT)
        self.assertEqual(resp.data["number"], "")
        self.assertTrue(resp.data["approval_required"])
        self.assertIn("مسودة", resp.data["detail"])

    def test_small_manual_journal_posts_immediately(self):
        resp = self._create("5000")

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.POSTED)
        self.assertTrue(resp.data["number"])

    def test_revenue_account_debit_over_threshold_is_saved_as_draft(self):
        """خصم تجاري مدين على حساب إيراد: نفس البوابة، مش المصروفات بس."""
        revenue = ChartOfAccount.objects.filter(company=self.company, kind="revenue").first()
        payload = self._payload("50000")
        payload["lines"][0]["account"] = revenue.pk

        resp = self.client.post(JOURNALS_URL, payload, format="json")

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.DRAFT)
        self.assertTrue(resp.data["approval_required"])

    def test_threshold_is_a_company_setting(self):
        self.company.manual_journal_approval_threshold = Decimal("100000")
        self.company.save(update_fields=["manual_journal_approval_threshold"])

        resp = self._create("50000")

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.POSTED)

    def test_posting_draft_without_approval_is_blocked(self):
        entry = JournalEntry.objects.get(pk=self._create("50000").data["id"])

        resp = self.client.post(f"{JOURNALS_URL}{entry.pk}/post/")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اعتماد", str(resp.data["detail"]))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)
        self.assertEqual(entry.number, "")

    def test_posting_draft_with_independent_approval_posts_and_numbers(self):
        entry = JournalEntry.objects.get(pk=self._create("50000").data["id"])
        self._approval(entry, amount="50000", approved_by=self.approver)

        resp = self.client.post(f"{JOURNALS_URL}{entry.pk}/post/")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], JournalEntry.Status.POSTED)
        self.assertTrue(resp.data["number"])

    def test_creator_own_approval_does_not_cover(self):
        entry = JournalEntry.objects.get(pk=self._create("50000").data["id"])
        self._approval(entry, amount="50000", approved_by=self.user)

        resp = self.client.post(f"{JOURNALS_URL}{entry.pk}/post/")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اعتماد", str(resp.data["detail"]))

    def test_approval_below_expense_amount_does_not_cover(self):
        entry = JournalEntry.objects.get(pk=self._create("50000").data["id"])
        self._approval(entry, amount="30000", approved_by=self.approver)

        resp = self.client.post(f"{JOURNALS_URL}{entry.pk}/post/")

        self.assertEqual(resp.status_code, 400, resp.content)
