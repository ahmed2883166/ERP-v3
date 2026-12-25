"""AST-9 — عكس مصروف مقدم بضريبة مدخلات يعكس القيد كما رُحّل.

التسجيل: مدين 1300 بالصافي + مدين 2100 بالضريبة / دائن الخزينة بالإجمالي.
العكس كان يردّ الإجمالي على 1300 وحده، فيبقى 1300 مدينًا بالضريبة و2100
محمّلًا بضريبة بلا مقابل — كسر دائم في الحسابين.
"""

from decimal import Decimal

from accruals.tests import AccrualsTestBase, gl_balance


class PrepaymentVatReversalTests(AccrualsTestBase):
    def _record_with_tax(self, total="10000", tax="1400"):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": total,
                "tax_amount": tax,
                "months": 10,
                "start_month": "2025-01-01",
                "description": "إيجار سنة بضريبة",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-01",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_reversal_clears_ledger_and_tax_accounts(self):
        data = self._record_with_tax()
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("1400"))
        resp = self.client.post(f"/api/accruals/prepayments/{data['id']}/reverse/", {}, format="json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        # الخزينة رجعت كاملة (الصافي + الضريبة).
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_reversal_without_tax_still_clears_ledger(self):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": "5000",
                "months": 5,
                "start_month": "2025-01-01",
                "description": "إيجار بلا ضريبة",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-01",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        prep_id = resp.data["id"]
        resp = self.client.post(f"/api/accruals/prepayments/{prep_id}/reverse/", {}, format="json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
