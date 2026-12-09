"""CF-01..04: انتحال المصدر، عكس قيد المستند، افتتاح الشهر، قيود CHECK."""

import datetime
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from accounting.models import AccountPeriodBalance, JournalEntry, JournalLine
from accounting.services import get_account, post_journal
from accounting.tests import make_company


class CfFixesTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.today = datetime.date.today()

    def _body(self, **extra):
        return {
            "company": self.company.pk,
            "entry_date": str(self.today),
            "description": "قيد يدوي",
            "lines": [
                {"account": self.cash.pk, "debit": "100", "credit": "0"},
                {"account": self.revenue.pk, "debit": "0", "credit": "100"},
            ],
            **extra,
        }

    def _post(self, amount, day, **kwargs):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            **kwargs,
        )

    def test_cf01_manual_journal_cannot_impersonate_system_source(self):
        for source in ("closing", "revaluation", "vat_settlement", "treasury_opening"):
            resp = self.client.post(
                "/api/accounting/journals/",
                self._body(source_type=source, source_id="999"),
                format="json",
            )
            # الحقلان لم يعودا في المسلسل: إرسالهما مرفوض أصلًا،
            # فلا قيد ينتحل مصدرًا نظاميًا.
            self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_cf02_document_journal_reverse_from_journal_screen_rejected(self):
        entry = self._post("570", self.today, source_type="sales_invoice", source_id="42")
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("شاشته", resp.data["detail"])
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=entry).exists())

        manual = self._post("100", self.today)
        resp = self.client.post(f"/api/accounting/journals/{manual.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_cf03_opening_from_stored_previous_month_equivalent(self):
        self._post("1000", datetime.date(2026, 1, 15))
        with CaptureQueriesContext(connection) as captured:
            self._post("500", datetime.date(2026, 2, 15))
        # لا تجميع افتتاحي على كل ما قبل فبراير: الافتتاح من إقفال
        # يناير المخزّن.
        full_history = [
            q["sql"]
            for q in captured.captured_queries
            if "SUM" in q["sql"].upper() and "entry_date\" < '2026-02-01'" in q["sql"]
        ]
        self.assertEqual(full_history, [])

        feb = AccountPeriodBalance.objects.get(company=self.company, account=self.cash, year=2026, month=2)
        self.assertEqual(feb.opening, Decimal("1000.00"))
        self.assertEqual(feb.closing, Decimal("1500.00"))

        # قيد رجعي في يناير يحدّث افتتاح فبراير وإقفاله بالفرق نفسه.
        self._post("200", datetime.date(2026, 1, 20))
        feb.refresh_from_db()
        self.assertEqual(feb.opening, Decimal("1200.00"))
        self.assertEqual(feb.closing, Decimal("1700.00"))

    def test_cf04_journal_line_check_constraints(self):
        entry = self._post("100", self.today)
        bad_lines = [
            {"debit": Decimal("-1"), "credit": Decimal("0")},
            {"debit": Decimal("0"), "credit": Decimal("-1")},
            {"debit": Decimal("10"), "credit": Decimal("10")},
            {"debit": Decimal("10"), "credit": Decimal("0"), "debit_fc": Decimal("-1")},
            {
                "debit": Decimal("10"),
                "credit": Decimal("0"),
                "debit_fc": Decimal("10"),
                "credit_fc": Decimal("10"),
            },
        ]
        for kwargs in bad_lines:
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    JournalLine.objects.bulk_create([JournalLine(entry=entry, account=self.cash, **kwargs)])
