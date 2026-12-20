"""M-035: القيد اليدوي صار نوع مستند في بوابة الاعتماد + إعداد حد على الشركة.

النصف المحايد من الإصلاح: `MANUAL_JOURNAL` في `FinancialApprovalRequest.DocType`
+ فرع في `resolve_document` + نطاق الفرع + إعداد
`Company.manual_journal_approval_threshold` (افتراضي 10,000 وقابل للتغيير).
إلزام الاعتماد نفسه (مسار المسودة ثم الترحيل) يأتي في خطوة تالية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from approvals.models import FinancialApprovalRequest
from approvals.services import approval_branch_q, resolve_document
from core.models import Branch
from retail.tests import make_company


class ManualJournalDocTypeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.expense_account = ChartOfAccount.objects.filter(company=cls.company, kind="expense").first()
        cls.liability = ChartOfAccount.objects.filter(company=cls.company, kind="liability").first()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع تانٍ")

    def _entry(self):
        return post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="قيد خصم يدوي",
            lines=[
                {"account": self.expense_account, "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": self.liability, "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )

    def test_manual_journal_is_a_document_type(self):
        self.assertEqual(FinancialApprovalRequest.DocType.MANUAL_JOURNAL, "MANUAL_JOURNAL")

    def test_resolve_document_returns_the_entry_and_its_debit_total(self):
        entry = self._entry()

        doc, snapshot, total, pct, amount = resolve_document(
            self.company, FinancialApprovalRequest.DocType.MANUAL_JOURNAL, entry.pk
        )

        self.assertEqual(doc.pk, entry.pk)
        self.assertEqual(total, Decimal("50000.00"))
        self.assertEqual(amount, Decimal("0"))
        self.assertEqual(pct, Decimal("0"))
        self.assertEqual(snapshot["description"], "قيد خصم يدوي")
        self.assertEqual(snapshot["status"], "POSTED")

    def test_resolve_document_rejects_another_company(self):
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة تانية لقيد يدوي")
        entry = self._entry()

        with self.assertRaises(ValueError):
            resolve_document(other_company, FinancialApprovalRequest.DocType.MANUAL_JOURNAL, entry.pk)

    def test_branch_scope_covers_manual_journals(self):
        entry = self._entry()
        req = FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.MANUAL_JOURNAL,
            document_id=entry.pk,
            document_number=entry.display_number,
            requested_amount=Decimal("50000"),
            reason="تجاوز حد القيد اليدوي",
            requested_by=self.user,
        )

        in_branch = FinancialApprovalRequest.objects.filter(approval_branch_q(self.branch), pk=req.pk)
        in_other = FinancialApprovalRequest.objects.filter(approval_branch_q(self.other_branch), pk=req.pk)

        self.assertTrue(in_branch.exists())
        self.assertFalse(in_other.exists())

    def test_company_threshold_defaults_to_ten_thousand_and_is_editable(self):
        self.assertEqual(self.company.manual_journal_approval_threshold, Decimal("10000.00"))

        self.company.manual_journal_approval_threshold = Decimal("25000")
        self.company.save(update_fields=["manual_journal_approval_threshold"])
        self.company.refresh_from_db()

        self.assertEqual(self.company.manual_journal_approval_threshold, Decimal("25000.00"))
