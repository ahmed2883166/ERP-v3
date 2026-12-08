"""R6: ميزان المراجعة بأقسام أول المدة والحركة وآخر المدة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import _stored_trial_balance, get_account, post_journal, trial_balance
from accounting.tests import make_company


class TrialBalanceR6Tests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.inventory = get_account(self.company, "1200")
        self.opening_equity = get_account(self.company, "3100")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")
        self._post(datetime.date(2026, 1, 10), self.cash, self.revenue, "1000")
        self._post(datetime.date(2026, 1, 15), self.inventory, self.opening_equity, "400")
        self._post(datetime.date(2026, 2, 5), self.expense, self.cash, "300")
        self._post(datetime.date(2026, 2, 20), self.cash, self.revenue, "200")

    def _post(self, entry_date, debit_account, credit_account, amount):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد R6",
            lines=[
                {"account": debit_account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": credit_account, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
        )

    def _assert_sections(self, result, *, movement):
        rows = {row["code"]: row for row in result["rows"]}

        cash = rows["1000"]
        self.assertEqual(cash["opening_balance"], Decimal("1000"))
        self.assertEqual(cash["opening_debit"], Decimal("1000"))
        self.assertEqual(cash["opening_credit"], Decimal("0"))
        self.assertEqual(cash["movement_debit"], Decimal(movement[0]))
        self.assertEqual(cash["movement_credit"], Decimal(movement[1]))
        self.assertEqual(cash["debit"], cash["movement_debit"])
        self.assertEqual(cash["credit"], cash["movement_credit"])
        self.assertEqual(cash["closing_balance"], Decimal("900"))
        self.assertEqual(cash["balance"], cash["closing_balance"])
        self.assertEqual(cash["closing_debit"], Decimal("900"))
        self.assertEqual(cash["closing_credit"], Decimal("0"))

        revenue = rows["4000"]
        self.assertEqual(revenue["opening_balance"], Decimal("-1000"))
        self.assertEqual(revenue["opening_debit"], Decimal("0"))
        self.assertEqual(revenue["opening_credit"], Decimal("1000"))
        self.assertEqual(revenue["closing_balance"], Decimal("-1200"))
        self.assertEqual(revenue["closing_debit"], Decimal("0"))
        self.assertEqual(revenue["closing_credit"], Decimal("1200"))

        # حساب برصيد افتتاحي فقط يبقى ظاهرًا ويدخل قسمي الافتتاح والختام.
        inventory = rows["1200"]
        self.assertEqual(inventory["opening_debit"], Decimal("400"))
        self.assertEqual(inventory["movement_debit"], Decimal("0"))
        self.assertEqual(inventory["movement_credit"], Decimal("0"))
        self.assertEqual(inventory["closing_debit"], Decimal("400"))

        totals = result["totals"]
        self.assertEqual(totals["opening"], {"debit": Decimal("1400"), "credit": Decimal("1400")})
        self.assertEqual(
            totals["movement"],
            {"debit": Decimal(movement[2]), "credit": Decimal(movement[2])},
        )
        self.assertEqual(totals["closing"], {"debit": Decimal("1600"), "credit": Decimal("1600")})
        self.assertEqual(totals["opening_debit"], totals["opening"]["debit"])
        self.assertEqual(totals["opening_credit"], totals["opening"]["credit"])
        self.assertEqual(totals["movement_debit"], totals["movement"]["debit"])
        self.assertEqual(totals["movement_credit"], totals["movement"]["credit"])
        self.assertEqual(totals["closing_debit"], totals["closing"]["debit"])
        self.assertEqual(totals["closing_credit"], totals["closing"]["credit"])
        # التوافق الخلفي: totals.debit/credit ما زالا إجمالي حركة الفترة.
        self.assertEqual(totals["debit"], totals["movement"]["debit"])
        self.assertEqual(totals["credit"], totals["movement"]["credit"])

    def test_full_month_stored_balance_has_matching_sections(self):
        date_from = datetime.date(2026, 2, 1)
        date_to = datetime.date(2026, 2, 28)
        stored = _stored_trial_balance(self.company, date_from, date_to)
        self.assertIsNotNone(stored)
        self._assert_sections(stored, movement=("200", "300", "500"))
        self.assertEqual(trial_balance(self.company, date_from=date_from, date_to=date_to), stored)

    def test_partial_period_live_balance_has_matching_sections(self):
        result = trial_balance(
            self.company,
            date_from=datetime.date(2026, 2, 5),
            date_to=datetime.date(2026, 2, 20),
        )
        # حركة النقدية داخل النطاق الجزئي هي قيدا 5 و20 فبراير نفسهما،
        # والافتتاحي قبل 5 فبراير؛ لذا الأقسام وإجمالياتها كما في الشهر.
        self._assert_sections(result, movement=("200", "300", "500"))

    def test_api_exposes_all_sections(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.get(
            "/api/accounting/trial-balance/",
            {
                "company": self.company.pk,
                "date_from": "2026-02-01",
                "date_to": "2026-02-28",
            },
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(response.status_code, 200, response.content)
        rows = {row["code"]: row for row in response.data["rows"]}
        self.assertEqual(Decimal(rows["1000"]["opening_debit"]), Decimal("1000"))
        self.assertEqual(Decimal(rows["1000"]["movement_credit"]), Decimal("300"))
        self.assertEqual(Decimal(rows["1000"]["closing_debit"]), Decimal("900"))
        self.assertEqual(Decimal(response.data["totals"]["opening"]["debit"]), Decimal("1400"))
        self.assertEqual(Decimal(response.data["totals"]["movement"]["credit"]), Decimal("500"))
        self.assertEqual(Decimal(response.data["totals"]["closing"]["debit"]), Decimal("1600"))
        self.assertEqual(Decimal(response.data["totals"]["closing"]["credit"]), Decimal("1600"))
