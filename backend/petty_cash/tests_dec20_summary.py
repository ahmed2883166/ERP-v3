"""بند ٢٢٨ — ملخص صناديق النثريات مقابل حساب 1020 في الدليل.

أرصدة الصناديق تُحسب من مستنداتها، ورصيد 1020 من القيود. بلا الملخص كان
أي فرق بين الاثنين (قيد يدوي على 1020، أو صندوق لم يُرحَّل تمويله) يمرّ
صامتًا بلا تقرير يُظهره.
"""

from decimal import Decimal

from accounting.services import get_account, post_journal

from .tests import PettyCashTestBase


class PettyCashSummaryTests(PettyCashTestBase):
    def _summary(self):
        resp = self.client.get("/api/petty_cash/funds/summary/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_summary_ties_funds_to_the_ledger(self):
        fund_id = self._create_fund(approved="10000", funding="10000")["id"]
        self.assertEqual(self._expense(fund_id, amount="4000").status_code, 201)
        data = self._summary()
        self.assertEqual(Decimal(data["funds_total"]), Decimal("6000"))
        self.assertEqual(Decimal(data["gl_balance"]), Decimal("6000"))
        self.assertEqual(Decimal(data["difference"]), Decimal("0"))
        self.assertTrue(data["reconciled"])
        self.assertEqual(data["gl_account_code"], "1020")
        self.assertEqual(len(data["funds"]), 1)

    def test_manual_ledger_entry_on_1020_is_reported_not_hidden(self):
        fund_id = self._create_fund(approved="10000", funding="10000")["id"]
        self.assertEqual(self._expense(fund_id, amount="4000").status_code, 201)
        # قيد يدوي على 1020 خارج مسار الصناديق: الفرق يجب أن يظهر.
        post_journal(
            company=self.company,
            entry_date=self._date("2026-01-15"),
            description="قيد يدوي على صندوق النثريات",
            lines=[
                {"account": get_account(self.company, "1020"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "6000"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            created_by=self.user,
        )
        data = self._summary()
        self.assertEqual(Decimal(data["funds_total"]), Decimal("6000"))
        self.assertEqual(Decimal(data["gl_balance"]), Decimal("7000"))
        self.assertEqual(Decimal(data["difference"]), Decimal("-1000"))
        self.assertFalse(data["reconciled"])

    def test_closed_fund_reports_zero_balance(self):
        fund_id = self._create_fund(approved="10000", funding="10000")["id"]
        self.assertEqual(self._expense(fund_id, amount="4000").status_code, 201)
        resp = self.client.post(
            f"/api/petty_cash/funds/{fund_id}/close/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = self._summary()
        self.assertEqual(Decimal(data["funds_total"]), Decimal("0"))
        self.assertEqual(Decimal(data["gl_balance"]), Decimal("0"))
        self.assertTrue(data["reconciled"])

    @staticmethod
    def _date(value):
        import datetime

        return datetime.date.fromisoformat(value)
