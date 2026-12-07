"""بند 39 + إعادة فتح فترة محددة.

39: إقفال السنة ممنوع وأقساط استهلاك مصروف مقدم (تأمين/إيجار
12 شهرًا) مستحقة حتى نهايتها لم تُرحَّل — كالإهلاك المستحق.
وإعادة فتح سنة بفترة محددة لا تفتح إلا فترة أغلقها إقفال السنة
نفسه؛ المغلقة يدويًا تُرفض وتبقى مغلقة والسنة مقفلة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, pre_close_check, preview_close, reopen_fiscal_year
from accounting.services import get_account, post_journal
from accounting.tests import make_company
from accruals.services import record_prepayment, run_amortization
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class ClosingPrepaymentBlockerTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(2024, 1, 1),
            description="تمويل",
        )

    def _insurance(self, *, months=12, start=datetime.date(2024, 1, 1)):
        return record_prepayment(
            company=self.company,
            expense_account=get_account(self.company, "6000"),
            total_amount=Decimal("12000"),
            months=months,
            start_month=start,
            description="تأمين سنة",
            treasury_account=self.cash,
            record_date=start,
            created_by=self.user,
        )

    def test_unposted_installments_block_close_then_allowed(self):
        self._insurance()
        # رُحّلت أقساط يناير–نوفمبر وبقي ديسمبر (1000) مستحقًا.
        for month in range(1, 12):
            run_amortization(self.company, 2024, month, user=self.user)

        blockers = pre_close_check(self.company, self.fy24)
        self.assertEqual([b["kind"] for b in blockers], ["prepayment_amortization_due"])
        self.assertEqual(blockers[0]["count"], 1)
        self.assertEqual(blockers[0]["path"], "/prepaid")
        self.assertEqual(blockers[0]["items"][0]["label"], "تأمين سنة")
        self.assertEqual(blockers[0]["items"][0]["date"], "2024-12-31")
        self.assertIn("1000", blockers[0]["items"][0]["detail"])
        self.assertFalse(preview_close(self.company, self.fy24)["can_close"])
        with self.assertRaisesRegex(ValueError, "استهلاك مصروفات مقدمة مستحق"):
            close_fiscal_year(self.company, self.fy24, user=self.user)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)

        result = run_amortization(self.company, 2024, 12, user=self.user)
        self.assertEqual(result["errors"], [])
        self.assertEqual(Decimal(result["total_amount"]), Decimal("1000.00"))

        self.assertEqual(pre_close_check(self.company, self.fy24), [])
        fy, _entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)

    def test_no_installments_posted_blocks_with_full_year_amount(self):
        self._insurance()
        blockers = pre_close_check(self.company, self.fy24)
        self.assertEqual([b["kind"] for b in blockers], ["prepayment_amortization_due"])
        self.assertIn("12 قسطًا", blockers[0]["items"][0]["detail"])
        self.assertIn("12000", blockers[0]["items"][0]["detail"])

    def test_installments_due_next_year_do_not_block(self):
        # يبدأ في السنة التالية: لا قسط مستحق حتى نهاية 2024.
        create_fiscal_year(self.company, 2025)
        self._insurance(start=datetime.date(2025, 1, 1))
        self.assertEqual(pre_close_check(self.company, self.fy24), [])
        fy, _entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)


class ReopenSpecificPeriodTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 15),
            description="إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
        )

    def test_manually_closed_period_refused_and_stays_closed(self):
        june = self.fy24.periods.get(start_date=datetime.date(2024, 6, 1))
        june.is_closed = True
        june.save(update_fields=["is_closed"])
        close_fiscal_year(self.company, self.fy24, user=self.user)
        june.refresh_from_db()
        self.assertTrue(june.is_closed)
        self.assertFalse(june.closed_by_year_close)

        with self.assertRaisesRegex(ValueError, "أُغلقت يدويًا"):
            reopen_fiscal_year(self.company, self.fy24, user=self.user, period=june)
        # لا شيء تغيّر: السنة والفترة مقفلتان كما كانتا.
        self.fy24.refresh_from_db()
        june.refresh_from_db()
        self.assertTrue(self.fy24.is_closed)
        self.assertTrue(june.is_closed)

    def test_year_close_closed_period_reopens(self):
        close_fiscal_year(self.company, self.fy24, user=self.user)
        march = self.fy24.periods.get(start_date=datetime.date(2024, 3, 1))
        self.assertTrue(march.closed_by_year_close)
        reopen_fiscal_year(self.company, self.fy24, user=self.user, period=march)
        states = {p.start_date.month: p.is_closed for p in self.fy24.periods.all()}
        self.assertFalse(states[3])
        self.assertEqual(sum(states.values()), 11)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)


class ClosingMoreBlockersTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.fy24 = create_fiscal_year(self.company, 2024)

    def test_payroll_cycle_overlapping_year_end_blocks(self):
        from hr.models import PayrollCycle

        PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2024, 12, 15),
            period_end=datetime.date(2025, 1, 15),
            payment_date=datetime.date(2025, 1, 20),
            status=PayrollCycle.Status.DRAFT,
        )
        blockers = pre_close_check(self.company, self.fy24)
        self.assertEqual([b["kind"] for b in blockers], ["payroll_cycles"])
        with self.assertRaisesRegex(ValueError, "دورات مرتبات"):
            close_fiscal_year(self.company, self.fy24, user=self.user)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)
