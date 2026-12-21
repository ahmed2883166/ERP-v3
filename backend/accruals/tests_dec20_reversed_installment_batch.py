"""إعادة استهلاك قسط عُكس بعد إقفال شهره — من التشغيل الجماعي.

التسلسل: قسط نوفمبر مُرحّل → نوفمبر يُقفل → يُعكس القيد في ديسمبر → القسط
محتاج إعادة ترحيل في أول فترة مفتوحة. `amortize_prepayment` بتعمل ده، لكن
`run_amortization` كان بيتخطّى المقدم قبل ما يناديها لأنه بيفحص إقفال الشهر
أولًا — فالحل موجود ومش بيتنفّذ من التشغيل الجماعي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import Period
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Amortization
from .services import amortize_prepayment, record_prepayment, reverse_amortization, run_amortization


class ReversedInstallmentRerunTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def _close_month(self, year, month):
        updated = Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(year, month, 1),
        ).update(is_closed=True)
        self.assertEqual(updated, 1)

    def _posted_november_row(self):
        prep = record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("12000"),
            months=12,
            start_month=datetime.date(2026, 11, 1),
            description="إيجار سنة",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 11, 1),
        )
        return prep, amortize_prepayment(prep, 2026, 11)

    def test_reversed_installment_is_reposted_by_the_batch_run(self):
        prep, row = self._posted_november_row()
        self.assertEqual(row.journal_entry.entry_date, datetime.date(2026, 11, 30))

        self._close_month(2026, 11)
        # العكس في ديسمبر — فترة مفتوحة. التاريخ صريح (أول ديسمبر) لأن
        # إعادة الترحيل تُؤرَّخ بتاريخ قيد العكس نفسه، والافتراضي «اليوم»
        # يجعل التست يعتمد على تاريخ تشغيله.
        reverse_amortization(row.pk, reversal_date=datetime.date(2026, 12, 1))

        result = run_amortization(self.company, 2026, 11)

        # مش skipped: القسط المعكوس يُرحَّل في أول فترة مفتوحة (ديسمبر).
        self.assertEqual(result["skipped"], [], result)
        self.assertEqual([row["prepayment"] for row in result["posted"]], [prep.pk], result)
        replacement = (
            Amortization.objects.filter(prepayment=prep, year=2026, month=11, status=Amortization.Status.POSTED)
            .exclude(pk=row.pk)
            .get()
        )
        self.assertEqual(replacement.journal_entry.entry_date, datetime.date(2026, 12, 1))

    def test_a_genuinely_closed_month_without_a_reversal_is_still_skipped(self):
        prep, _row = self._posted_november_row()
        self._close_month(2026, 11)
        # قسط نوفمبر مرحّل وسليم: لا إعادة ترحيل، والتشغيل يتخطّاه.
        result = run_amortization(self.company, 2026, 11)
        self.assertEqual([row["prepayment"] for row in result["posted"]], [], result)
        reasons = {row["prepayment"]: row["reason"] for row in result["skipped"]}
        self.assertEqual(reasons.get(prep.pk), "مستهلك بالفعل")
