"""TRE-2 — أعمار الشيكات بتاريخ ماضٍ: تقرير تاريخي لا حالة حالية.

شيك حُصّل لاحقًا أو أُلغي لاحقًا كان يظهر مفتوحًا في تقرير سنة سابقة،
وشيك صدر بعد التاريخ كان يظهر فيه. الحكم هنا من تواريخ المستندات:
تاريخ الإصدار، وقيد التحصيل/الصرف، وقيد عكسه عند الارتداد، وتاريخ
إجراء الإلغاء.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import get_account, post_journal
from cheques.models import Cheque
from cheques.services import cheque_aging, create_cheque
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeAgingHistoricalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل أعمار", opening_balance=Decimal("1000")
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الأعمار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
        )

    def _cheque(self, number, issue, due, amount="100"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=issue,
            due_date=due,
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _entry(self, cheque, on, source_type, source_id, debit_code, credit_code):
        return post_journal(
            company=self.company,
            entry_date=on,
            description=f"قيد {source_type}",
            lines=[
                {"account": get_account(self.company, debit_code), "debit": cheque.amount},
                {"account": get_account(self.company, credit_code), "credit": cheque.amount},
            ],
            source_type=source_type,
            source_id=source_id,
            created_by=self.user,
            branch=self.branch,
        )

    def _clear(self, cheque, on):
        entry = self._entry(cheque, on, "cheque_clearance", str(cheque.pk), "1010", "1100")
        cheque.status = Cheque.Status.CLEARED
        cheque.cleared_at = timezone.now()
        cheque.journal_entry = entry
        cheque.save(update_fields=["status", "cleared_at", "journal_entry"])
        return cheque

    def _bounce(self, cheque, on):
        """ارتداد بعد التحصيل: قيد عكس مؤرخ بتاريخ الارتداد."""
        reversal = self._entry(cheque, on, "cheque_bounce_reversal", str(cheque.pk), "1100", "1010")
        cheque.status = Cheque.Status.BOUNCED
        cheque.bounced_at = timezone.now()
        cheque.action_date = on
        cheque.reversal_entry = reversal
        cheque.save(update_fields=["status", "bounced_at", "action_date", "reversal_entry"])
        return cheque

    def test_cheque_cleared_later_is_open_in_earlier_report(self):
        cheque = self._cheque("H-1", datetime.date(2025, 1, 10), datetime.date(2025, 2, 10), "1800")
        self._clear(cheque, datetime.date(2026, 3, 1))
        report = cheque_aging(self.company, as_of_date=datetime.date(2025, 12, 31))
        self.assertEqual(report["open_count"], 1)
        self.assertEqual(report["grand_total"], Decimal("1800.00"))
        today_report = cheque_aging(self.company, as_of_date=datetime.date(2026, 12, 31))
        self.assertEqual(today_report["open_count"], 0)

    def test_cheque_issued_after_report_date_is_excluded(self):
        self._cheque("H-2", datetime.date(2026, 6, 1), datetime.date(2026, 7, 1), "500")
        report = cheque_aging(self.company, as_of_date=datetime.date(2025, 12, 31))
        self.assertEqual(report["open_count"], 0)
        self.assertEqual(report["grand_total"], Decimal("0"))

    def test_cheque_cancelled_later_counts_before_cancellation_only(self):
        cheque = self._cheque("H-3", datetime.date(2025, 1, 10), datetime.date(2025, 2, 10), "700")
        cheque.status = Cheque.Status.CANCELLED
        cheque.action_date = datetime.date(2026, 5, 1)
        cheque.save(update_fields=["status", "action_date"])
        before = cheque_aging(self.company, as_of_date=datetime.date(2025, 12, 31))
        self.assertEqual(before["open_count"], 1)
        self.assertEqual(before["grand_total"], Decimal("700.00"))
        after = cheque_aging(self.company, as_of_date=datetime.date(2026, 6, 1))
        self.assertEqual(after["open_count"], 0)

    def test_cheque_bounced_after_clearance_is_open_again(self):
        cheque = self._cheque("H-4", datetime.date(2025, 1, 10), datetime.date(2025, 2, 10), "900")
        self._clear(cheque, datetime.date(2025, 3, 1))
        self._bounce(cheque, datetime.date(2025, 4, 1))
        # بين التحصيل والارتداد: مصفّى.
        during = cheque_aging(self.company, as_of_date=datetime.date(2025, 3, 15))
        self.assertEqual(during["open_count"], 0)
        # بعد الارتداد: ورقة مفتوحة مرة أخرى.
        after = cheque_aging(self.company, as_of_date=datetime.date(2025, 12, 31))
        self.assertEqual(after["open_count"], 1)
        self.assertEqual(after["grand_total"], Decimal("900.00"))

    def test_current_report_matches_live_status(self):
        self._cheque("H-5", datetime.date(2025, 1, 10), datetime.date(2025, 2, 10), "300")
        cleared = self._cheque("H-6", datetime.date(2025, 1, 10), datetime.date(2025, 2, 10), "400")
        self._clear(cleared, datetime.date(2025, 3, 1))
        report = cheque_aging(self.company)
        self.assertEqual(report["open_count"], 1)
        self.assertEqual(report["grand_total"], Decimal("300.00"))
