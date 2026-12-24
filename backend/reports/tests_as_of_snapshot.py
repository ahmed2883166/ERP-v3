"""لقطة بتاريخ: كل رقم يُقرأ كما في تاريخه، لا كما في اليوم.

الاختبار يبني حركة في يناير وأخرى في فبراير، ويتحقق أن لقطة ٣١ يناير
لا ترى حركة فبراير — في الميزانية ولا في النقدية — وأن الميزان متوازن،
وأن اللقطة قراءة فقط.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_or_create_account, post_journal
from reports.services import as_of_snapshot
from reports.tests import make_company


class AsOfSnapshotTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._revenue(datetime.date(2026, 1, 10), "1000", "مبيعات يناير")
        self._revenue(datetime.date(2026, 2, 10), "500", "مبيعات فبراير")

    def _revenue(self, day, amount, description):
        post_journal(
            company=self.company,
            entry_date=day,
            description=description,
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal(amount), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal(amount)},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_snapshot_reads_the_company_as_of_the_given_date(self):
        january = as_of_snapshot(self.company, datetime.date(2026, 1, 31))
        february = as_of_snapshot(self.company, datetime.date(2026, 2, 28))

        self.assertEqual(january["as_of"], "2026-01-31")
        self.assertEqual(Decimal(january["balance_sheet"]["assets"]), Decimal("1000.00"))
        self.assertEqual(Decimal(january["balance_sheet"]["net_income"]), Decimal("1000.00"))
        self.assertEqual(Decimal(january["cash"]), Decimal("1000.00"))
        self.assertTrue(january["balance_sheet"]["balanced"])
        self.assertTrue(january["trial_balance"]["balanced"])
        self.assertTrue(january["read_only"])

        # فبراير يرى الحركتين: ١٥٠٠ لا ٥٠٠.
        self.assertEqual(Decimal(february["balance_sheet"]["assets"]), Decimal("1500.00"))
        self.assertEqual(Decimal(february["cash"]), Decimal("1500.00"))

    def test_snapshot_includes_aging_and_inventory_blocks(self):
        payload = as_of_snapshot(self.company, datetime.date(2026, 2, 28))

        for key in ("receivables", "payables", "inventory", "trial_balance", "balance_sheet"):
            self.assertIn(key, payload)
        self.assertEqual(Decimal(payload["receivables"]["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["payables"]["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["inventory"]["value"]), Decimal("0.00"))

    def test_query_count_is_bounded(self):
        """القياس: ٥٠ استعلامًا لشركة بحركتين — السقف ٧٠ (هامش بلا N+1)."""
        with CaptureQueriesContext(connection) as ctx:
            as_of_snapshot(self.company, datetime.date(2026, 2, 28))

        self.assertLessEqual(
            len(ctx.captured_queries), 70, f"عدد استعلامات اللقطة تجاوز السقف ({len(ctx.captured_queries)})"
        )
