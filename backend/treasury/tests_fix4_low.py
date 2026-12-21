"""دفعة 4 — خ-11 وكسر3."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transaction, settle_closed_fx_position
from .tests_dec20_tre2_settle_closed_fx import SettleClosedFxBase


class ManualControlCounterpartTests(SettleClosedFxBase, TestCase):
    def test_manual_counterpart_control_account_refused_document_path_allowed(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        with self.assertRaises(ValueError) as caught:
            post_treasury_transaction(
                company=self.company,
                treasury_account=cash,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("100"),
                transaction_date=self.today,
                counterpart_account=get_account(self.company, "1100"),
                manual_counterpart=True,
            )
        self.assertIn("رقابي", str(caught.exception))
        # مسار المستندات (بلا علم يدوي) يبقى كما هو.
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100"),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "1100"),
        )
        self.assertIsNotNone(txn.journal_entry_id)


class SettleClosedFxAgainTests(SettleClosedFxBase, TestCase):
    def test_new_residual_after_reopen_can_settle_again(self):
        self._base_movement(Decimal("50"))
        settle_closed_fx_position(self.company, self.account, reason="تسوية أولى", as_of=self.today)
        # تشغيل ثانٍ على البقية نفسها: لا بقية الآن فيُرفض.
        with self.assertRaises(ValueError):
            settle_closed_fx_position(self.company, self.account, reason="تكرار", as_of=self.today)
        # بقية جديدة بعد إعادة الفتح والإغلاق. التسوية صفّرت الرصيد
        # التشغيلي في القاعدة؛ حدّث الكائن قبل الحركة الثانية وإلا
        # أُضيفت الـ700 على الـ50 القديمة في الذاكرة فصارت البقية 750.
        self.account.refresh_from_db()
        self._base_movement(Decimal("700"))
        row = self._row()
        self.assertTrue(row["needs_settlement"])
        # unrevalued_base في الملخص إجمالي (٥٠ سُوّيت + ٧٠٠ جديدة)؛
        # مبلغ التسوية نفسه البقية الجديدة وحدها كما يؤكد result أدناه.
        self.assertEqual(row["unrevalued_base"], "750.00")
        result = settle_closed_fx_position(self.company, self.account, reason="بقية جديدة", as_of=self.today)
        self.assertTrue(result["posted"])
        self.assertEqual(result["unrevalued_base"], "700.00")

    def test_future_settlement_date_refused(self):
        self._base_movement(Decimal("50"))
        with self.assertRaises(ValueError) as caught:
            settle_closed_fx_position(
                self.company,
                self.account,
                reason="مستقبل",
                as_of=self.today + datetime.timedelta(days=1),
            )
        self.assertIn("المستقبل", str(caught.exception))
