"""ربحية النشاط الموحدة: صف لكل نشاط + «غير مُوزَّع» = صافي قائمة الدخل بالقرش.

البُعد النشاطي من `source_type` في القيد نفسه — فالتست يبني قيودًا بمصادر
موديولات مختلفة ويتحقق أن كل نشاط أخذ إيراده وتكلفته، وأن ما لا ينتمي
لنشاط ظهر «غير مُوزَّع»، وأن المجموع يطابق قائمة الدخل بلا فرق.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_or_create_account, post_journal
from reports.services import activity_profitability
from reports.tests import make_company


class ActivityProfitabilityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.day = datetime.date(2026, 5, 10)

    def _entry(self, source_type, lines, description):
        post_journal(
            company=self.company,
            entry_date=self.day,
            description=description,
            lines=lines,
            source_type=source_type,
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _cash(self):
        return get_or_create_account(self.company, "1000")

    def _revenue(self, source_type, code, amount, description):
        self._entry(
            source_type,
            [
                {"account": self._cash(), "debit": Decimal(amount), "credit": 0},
                {"account": get_or_create_account(self.company, code), "debit": 0, "credit": Decimal(amount)},
            ],
            description,
        )

    def _payload(self):
        return activity_profitability(self.company, self.day, self.day)

    def test_each_activity_gets_its_own_revenue_and_direct_cost(self):
        self._revenue("sales_invoice", "4000", "1000", "مبيعات تجزئة")
        self._revenue("restaurant_order", "4000", "400", "طلب مطعم")
        self._revenue("visit_invoice", "4310", "250", "فاتورة زيارة")
        # مستخلص مقاولات بتكلفته المباشرة (6300) — نفس مصدر النشاط.
        self._entry(
            "progress_billing",
            [
                {"account": self._cash(), "debit": Decimal("700"), "credit": 0},
                {"account": get_or_create_account(self.company, "4300"), "debit": 0, "credit": Decimal("700")},
            ],
            "مستخلص",
        )
        self._entry(
            "progress_billing",
            [
                {"account": get_or_create_account(self.company, "6300"), "debit": Decimal("300"), "credit": 0},
                {"account": self._cash(), "debit": 0, "credit": Decimal("300")},
            ],
            "تكلفة مشروع",
        )
        # مصروف إداري بلا نشاط: يظهر «غير مُوزَّع».
        self._entry(
            "journal_entry",
            [
                {"account": get_or_create_account(self.company, "6000"), "debit": Decimal("120"), "credit": 0},
                {"account": self._cash(), "debit": 0, "credit": Decimal("120")},
            ],
            "مصروف إداري",
        )

        payload = self._payload()
        rows = {row["activity"]: row for row in payload["rows"]}

        self.assertEqual(Decimal(rows["retail"]["revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(rows["restaurant"]["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(rows["medical"]["revenue"]), Decimal("250.00"))
        self.assertEqual(Decimal(rows["contracting"]["revenue"]), Decimal("700.00"))
        self.assertEqual(Decimal(rows["contracting"]["direct_cost"]), Decimal("300.00"))
        self.assertEqual(Decimal(rows["contracting"]["gross_profit"]), Decimal("400.00"))
        self.assertEqual(Decimal(rows["contracting"]["margin_pct"]), Decimal("57.14"))

        # الإجمالي = مجموع الصفوف.
        self.assertEqual(
            Decimal(payload["totals"]["revenue"]),
            sum((Decimal(row["revenue"]) for row in payload["rows"]), Decimal("0")),
        )
        self.assertEqual(Decimal(payload["unallocated"]["direct_cost"]), Decimal("120.00"))
        self.assertEqual(Decimal(payload["unallocated"]["net"]), Decimal("-120.00"))

    def test_activities_plus_unallocated_equal_the_income_statement(self):
        self._revenue("sales_invoice", "4000", "900", "مبيعات")
        self._revenue("waybill", "4010", "300", "نقل")
        self._entry(
            "journal_entry",
            [
                {"account": get_or_create_account(self.company, "6100"), "debit": Decimal("75"), "credit": 0},
                {"account": self._cash(), "debit": 0, "credit": Decimal("75")},
            ],
            "مصروف بنكي",
        )

        payload = self._payload()
        reconciliation = payload["reconciliation"]

        self.assertEqual(Decimal(reconciliation["difference"]), Decimal("0"))
        self.assertTrue(reconciliation["reconciled"])
        self.assertEqual(
            Decimal(reconciliation["activities_net"]) + Decimal(reconciliation["unallocated_net"]),
            Decimal(reconciliation["income_statement_net"]),
        )

    def test_query_count_is_bounded(self):
        for index in range(5):
            self._revenue("sales_invoice", "4000", str(100 + index), f"مبيعات {index}")

        with CaptureQueriesContext(connection) as ctx:
            activity_profitability(self.company, self.day, self.day)

        self.assertLessEqual(len(ctx.captured_queries), 40, "عدد استعلامات ربحية النشاط تجاوز السقف")
