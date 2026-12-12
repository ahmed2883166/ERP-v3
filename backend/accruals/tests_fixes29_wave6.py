"""fixes29 wave6 — accruals: `_money` يرفض غير الرقمي وNaN/Infinity وأكثر من
منزلتين، وتاريخ دفع مستقبلي مرفوض."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .services import _money
from .tests import AccrualsTestBase


class MoneyValidationTests(AccrualsTestBase):
    def test_non_numeric_and_non_finite_amounts_are_rejected(self):
        for raw in ("abc", "NaN", "Infinity", "-Infinity", None):
            with self.assertRaises(ValidationError, msg=str(raw)):
                _money(raw)

    def test_more_than_two_decimals_is_rejected_instead_of_rounded(self):
        with self.assertRaises(ValidationError):
            _money("10.005")
        self.assertEqual(_money("10.00"), Decimal("10.00"))


class FuturePaymentDateTests(AccrualsTestBase):
    def test_paying_with_a_future_date_is_refused(self):
        accrual = self._record_accrual()
        future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        resp = self._pay(accrual["id"], "1000", date=future)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المستقبل", str(resp.content, "utf-8"))

    def test_paying_with_a_past_date_still_works(self):
        accrual = self._record_accrual()
        resp = self._pay(accrual["id"], "1000", date="2025-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
