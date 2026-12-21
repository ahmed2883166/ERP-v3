"""دفعة ٢ خزينة: خامسًا-٣ تسوية مركز متكررة/مستقبلية، خ-١١ مقابل رقابي يدوي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account

from .services import assert_manual_counterpart_allowed, settle_closed_fx_position
from .tests_dec20_tre2_settle_closed_fx import SettleClosedFxBase


class Fix2SettleRepeatTests(SettleClosedFxBase, TestCase):
    def test_second_close_settles_only_new_residual(self):
        self._base_movement(Decimal("50"))
        settle_closed_fx_position(self.company, self.account, reason="إغلاق أول", as_of=self.today)
        # أُعيد فتح المركز وأُغلق ببقية جديدة 700.
        self.account.refresh_from_db()
        self._base_movement(Decimal("700"))
        row = self._row()
        self.assertTrue(row["needs_settlement"])
        preview = settle_closed_fx_position(
            self.company, self.account, reason="معاينة ثانٍ", as_of=self.today, dry_run=True
        )
        self.assertEqual(preview["unrevalued_base"], "700.00", preview)
        result = settle_closed_fx_position(self.company, self.account, reason="إغلاق ثانٍ", as_of=self.today)
        self.assertEqual(result["unrevalued_base"], "700.00")
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("0"))
        with self.assertRaises(ValueError):
            settle_closed_fx_position(self.company, self.account, reason="ثالث بلا بقية", as_of=self.today)

    def test_future_settlement_date_is_refused(self):
        self._base_movement(Decimal("50"))
        with self.assertRaises(ValueError) as caught:
            settle_closed_fx_position(
                self.company,
                self.account,
                reason="مستقبلي",
                as_of=self.today + datetime.timedelta(days=1),
            )
        self.assertIn("المستقبل", str(caught.exception))

    def test_manual_counterpart_control_account_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            assert_manual_counterpart_allowed(get_account(self.company, "1100"))
        self.assertIn("رقابي", str(caught.exception))
        # حساب عادي يمرّ.
        assert_manual_counterpart_allowed(get_account(self.company, "6000"))
