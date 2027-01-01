"""ترقيم قيود اليومية عند الترحيل لا عند الإنشاء (موديول المحاسبة)."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, seed_default_chart
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods


class JournalNumberAtPostingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة القيود")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()

    def _draft(self, number=""):
        return JournalEntry.objects.create(
            company=self.company,
            number=number,
            entry_date=datetime.date(2026, 1, 1),
            status=JournalEntry.Status.DRAFT,
        )

    def test_draft_entry_has_no_number_and_is_labelled_draft(self):
        entry = self._draft()
        self.assertEqual(entry.number, "")
        self.assertEqual(entry.display_number, f"مسودة #{entry.pk}")

    def test_many_drafts_share_the_empty_number(self):
        first = self._draft()
        second = self._draft()
        self.assertEqual(JournalEntry.objects.filter(company=self.company, number="").count(), 2)
        self.assertNotEqual(first.display_number, second.display_number)

    def test_post_journal_numbers_at_posting(self):
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 1),
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type="manual",
            branch=self.branch,
        )
        self.assertEqual(entry.number, "JE-00001")
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(entry.display_number, "JE-00001")

    def test_legacy_draft_keeps_its_number(self):
        entry = self._draft(number="JE-DRAFT-9")
        self.assertEqual(entry.display_number, "JE-DRAFT-9")
