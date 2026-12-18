"""حارس ترتيب التقديم: «ضريبة قائمة» لا «صافي غير صفر» (VAT #5).

حارس اتساق داخلي: تقديم شهر قبل سابقه يجعل اللاحق يضم ضريبة السابق في
افتتاحيه فيُعلن مرتين. المصدر حركة القيد المرحّل على 2100، والشرط أن
تكون الضريبة **قائمة** (قيد غير معكوس):

- شهر ضريبته مبيعات ومدخلات متساويتان (صافي صفر) وما زال غير مقدَّم
  **يمنع**: الإفصاح لم يتم والحركة قائمة.
- شهر عُكس بالكامل لا يمنع: لا أثر له على 2100.
- القيد اليدوي على 2100 يمنع (ليس مستندًا ولا يظهر في فحص المستندات).
- حركات سداد/تسوية الإقرارات لا تمنع (ليست ضريبة جديدة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from tax.services import (
    create_vat_return,
    reverse_vat_settlement,
    settle_vat_return,
    submit_vat_return,
)
from treasury.models import TreasuryAccount

JAN = (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
FEB = (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
MAR = (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))


class VatOrderGuardTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    def _entry(self, amount, day, *, source_type="", debit=False):
        lines = (
            [
                {"account": get_account(self.company, "2100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": amount},
            ]
            if debit
            else [
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": amount},
            ]
        )
        return post_journal(
            company=self.company,
            entry_date=day,
            description="ضريبة",
            lines=lines,
            source_type=source_type,
            created_by=self.user,
        )

    def test_manual_entry_month_blocks(self):
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        with self.assertRaisesMessage(ValueError, "قبل إقرار 2026-01"):
            submit_vat_return(feb, user=self.user)

    def test_zero_net_month_with_real_activity_blocks(self):
        """مخرجات 1,400 ومدخلات 1,400: صافي صفر لكن الإفصاح لم يتم."""
        self._entry(Decimal("1400"), datetime.date(2026, 1, 10))
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20), debit=True)
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        with self.assertRaisesMessage(ValueError, "قبل إقرار 2026-01"):
            submit_vat_return(feb, user=self.user)

    def test_fully_reversed_month_does_not_block(self):
        entry = self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        reverse_journal(entry, created_by=self.user, entry_date=datetime.date(2026, 1, 25))
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        submit_vat_return(feb, user=self.user)
        feb.refresh_from_db()
        self.assertEqual(feb.status, "SUBMITTED")

    def test_settlement_movement_does_not_block(self):
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        self._entry(Decimal("1400"), datetime.date(2026, 2, 10), source_type="vat_settlement", debit=True)
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        submit_vat_return(feb, user=self.user)
        feb.refresh_from_db()
        self.assertEqual(feb.status, "SUBMITTED")

    def test_reversal_in_later_month_keeps_both_months(self):
        """قيد يناير عُكس في فبراير: يناير يبقى معلّقًا، وفبراير يحمل أثر العكس."""
        entry = self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        reverse_journal(entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        # يناير ما زال فيه حركة لم تُعلن: لا يُشطب بأثر رجعي.
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        with self.assertRaisesMessage(ValueError, "قبل إقرار 2026-01"):
            submit_vat_return(feb, user=self.user)
        # بعد تقديم يناير، فبراير فيه أثر العكس نفسه فلا يمنع مارس.
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        submit_vat_return(feb, user=self.user)
        mar = create_vat_return(self.company, MAR[0], MAR[1], user=self.user)
        submit_vat_return(mar, user=self.user)
        mar.refresh_from_db()
        self.assertEqual(mar.status, "SUBMITTED")

    def test_reversed_settlement_does_not_block_and_reopens_the_return(self):
        """عكس سداد إقرار (نفس الشهر): الإقرار يرجع مفتوحًا ولا يمنع الشهر التالي.

        السداد وعكسه حركتان على 2100 لكنهما ليستا ضريبة جديدة على مستندات،
        فلا تدخلان حارس الترتيب. ولأن الإقرار يعود غير مسدَّد، إعادة تقديمه
        أو تقديم الشهر التالي تبقى ممكنة.
        """
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        settle_vat_return(
            jan,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 2, 10),
            user=self.user,
        )
        jan.refresh_from_db()
        self.assertEqual(jan.status, "SETTLED")
        self.assertIsNotNone(jan.settlement_entry_id)
        reverse_vat_settlement(jan, user=self.user)
        jan.refresh_from_db()
        self.assertEqual(jan.status, "SUBMITTED")
        self.assertIsNone(jan.settlement_entry_id)
        self.assertEqual(jan.paid_amount, Decimal("0"))
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        submit_vat_return(feb, user=self.user)
        mar = create_vat_return(self.company, MAR[0], MAR[1], user=self.user)
        submit_vat_return(mar, user=self.user)
        mar.refresh_from_db()
        self.assertEqual(mar.status, "SUBMITTED")

    def _reversed_as_treasury(self, entry, day):
        """يعكس القيد كما يفعل مسار الخزينة: وسم treasury_reversal بمرجع الحركة."""
        from accounting.models import JournalEntry

        reversal = reverse_journal(entry, created_by=self.user, entry_date=day)
        JournalEntry.objects.filter(pk=reversal.pk).update(source_type="treasury_reversal", source_id=str(entry.pk))
        return reversal

    def test_settlement_reversal_in_later_month_does_not_block(self):
        """سداد إقرار في فبراير وعكسه في مارس: مارس ليس شهرًا ضريبيًا معلّقًا.

        الاستبعاد بمرجع العكس لا بوسمه: الأصل قيد سداد (`vat_settlement`)
        فلا ضريبة جديدة على 2100 من عكسه.
        """
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        settlement = self._entry(Decimal("1400"), datetime.date(2026, 2, 10), source_type="vat_settlement", debit=True)
        self._reversed_as_treasury(settlement, datetime.date(2026, 3, 5))
        mar = create_vat_return(self.company, MAR[0], MAR[1], user=self.user)
        submit_vat_return(mar, user=self.user)
        mar.refresh_from_db()
        self.assertEqual(mar.status, "SUBMITTED")

    def test_reversal_of_a_real_tax_movement_still_blocks(self):
        """عكس حركة خزينة تحمل ضريبة فعلية يظل محسوبًا (لا إعفاء بالوسم)."""
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20), source_type="treasury_transaction")
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        original = self._entry(Decimal("900"), datetime.date(2026, 1, 25), source_type="treasury_transaction")
        self._reversed_as_treasury(original, datetime.date(2026, 3, 5))
        mar = create_vat_return(self.company, MAR[0], MAR[1], user=self.user)
        with self.assertRaisesMessage(ValueError, "قبل إقرار 2026-01"):
            submit_vat_return(mar, user=self.user)

    def test_guard_query_count(self):
        """الحارس ٤ قراءات ثابتة: المُقدَّم، سطور 2100، تواريخ العكس، ونوع
        مصدر القيود المعكوسة. العدد لا ينمو مع حجم الدفتر."""
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from tax.services import _earlier_unfiled_vat_month

        with CaptureQueriesContext(connection) as ctx:
            _earlier_unfiled_vat_month(self.company, feb.period_start)
        self.assertLessEqual(len(ctx.captured_queries), 4, [q["sql"][:80] for q in ctx.captured_queries])

    def test_filed_month_does_not_block(self):
        self._entry(Decimal("1400"), datetime.date(2026, 1, 20))
        jan = create_vat_return(self.company, JAN[0], JAN[1], user=self.user)
        submit_vat_return(jan, user=self.user)
        feb = create_vat_return(self.company, FEB[0], FEB[1], user=self.user)
        submit_vat_return(feb, user=self.user)
        feb.refresh_from_db()
        self.assertEqual(feb.status, "SUBMITTED")
