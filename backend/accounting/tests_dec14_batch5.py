"""مراجعة 14/12 — الدفعة 5: القيد الافتتاحي والتقريب.

- مبالغ بأكثر من منزلتين كانت تُجمع قبل التقريب ثم تُقرَّب عند الحفظ،
  فيُرحَّل قيد غير متوازن بقرش (200.02 مقابل 200.01).
- القيد الافتتاحي القديم غير المتوازن كان بلا مسار تصحيح: عكسه
  يُرفض لأنه غير متوازن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.opening import post_opening_entry
from accounting.services import effective_journal_lines, get_account, post_journal, reverse_journal
from accounting.tests import make_company

DAY = datetime.date(2026, 1, 15)


class SubPiasterBalanceTests(TestCase):
    """(5) التقريب للقرش قبل فحص التوازن."""

    def setUp(self):
        self.company, self.user = make_company()
        self.asset_a = get_account(self.company, "1200")
        self.asset_b = get_account(self.company, "1300")
        self.revenue = get_account(self.company, "4000")
        self.equity = get_account(self.company, "3100")

    def test_post_journal_refuses_lines_unbalanced_after_rounding(self):
        # 0.005 + 0.005 = 0.01 قبل التقريب، وبعد التقريب 0.01 + 0.01 = 0.02
        # مقابل دائن 0.01 — قيد غير متوازن بقرش.
        with self.assertRaisesMessage(ValueError, "غير متوازن"):
            post_journal(
                company=self.company,
                entry_date=DAY,
                description="قيد بكسور قرش",
                lines=[
                    {"account": self.asset_a, "debit": Decimal("100.005")},
                    {"account": self.asset_b, "debit": Decimal("100.005")},
                    {"account": self.revenue, "credit": Decimal("200.01")},
                ],
            )

    def test_post_journal_stores_balanced_rounded_amounts(self):
        entry = post_journal(
            company=self.company,
            entry_date=DAY,
            description="قيد يتوازن بعد التقريب",
            lines=[
                {"account": self.asset_a, "debit": Decimal("100.004")},
                {"account": self.revenue, "credit": Decimal("100.004")},
            ],
        )
        total_debit = sum(l.debit for l in entry.lines.all())
        total_credit = sum(l.credit for l in entry.lines.all())
        self.assertEqual(total_debit, total_credit)
        self.assertEqual(total_debit, Decimal("100.00"))

    def test_opening_entry_with_sub_piaster_lines_is_refused(self):
        with self.assertRaisesMessage(ValueError, "غير متوازن"):
            post_opening_entry(
                self.company,
                lines=[
                    {"account": self.asset_a, "debit": Decimal("100.005")},
                    {"account": self.asset_b, "debit": Decimal("100.005")},
                    {"account": self.equity, "credit": Decimal("200.01")},
                ],
                entry_date=DAY,
                user=self.user,
            )
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="opening_entry").exists())

    def test_opening_entry_rounds_and_posts_balanced(self):
        entry = post_opening_entry(
            self.company,
            lines=[
                {"account": self.asset_a, "debit": Decimal("100.004")},
                {"account": self.equity, "credit": Decimal("100.004")},
            ],
            entry_date=DAY,
            user=self.user,
        )
        self.assertEqual(sum(l.debit for l in entry.lines.all()), sum(l.credit for l in entry.lines.all()))


class LegacyUnbalancedReversalTests(TestCase):
    """(13) قيد قديم غير متوازن لا يبقى بلا مسار تصحيح."""

    def setUp(self):
        self.company, self.user = make_company()
        self.ar = get_account(self.company, "1200")
        self.equity = get_account(self.company, "3100")
        # قيد افتتاحي قديم مُرحَّل بفرق قرش واحد (قبل حارس التقريب).
        self.legacy = JournalEntry.objects.create(
            company=self.company,
            entry_date=DAY,
            description="قيد افتتاحي قديم غير متوازن",
            source_type="opening_entry",
            source_id="legacy",
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(entry=self.legacy, account=self.ar, debit=Decimal("200.02"))
        JournalLine.objects.create(entry=self.legacy, account=self.equity, credit=Decimal("200.01"))

    def test_unbalanced_legacy_entry_can_be_reversed(self):
        reversal = reverse_journal(self.legacy, created_by=self.user)
        self.assertIsNotNone(reversal.pk)
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.status, JournalEntry.Status.REVERSED)

    def test_reversal_clears_the_touched_account(self):
        # فرق القرش في القيد الأصلي لا يُمحى حسابيًا (القيد نفسه مختل)،
        # لكن الحساب الذي حُرّك يُصفَّر ويبقى الفرق في 3100 حيث يُصحَّح،
        # بدل أن يبقى القيد القديم مقفولًا بلا أي مسار.
        reverse_journal(self.legacy, created_by=self.user)
        ar_net = sum(
            (line.debit - line.credit for line in effective_journal_lines(self.company).filter(account=self.ar)),
            Decimal("0"),
        )
        self.assertEqual(ar_net, Decimal("0.00"))
        equity_net = sum(
            (line.debit - line.credit for line in effective_journal_lines(self.company).filter(account=self.equity)),
            Decimal("0"),
        )
        self.assertEqual(equity_net, Decimal("0.01"))
