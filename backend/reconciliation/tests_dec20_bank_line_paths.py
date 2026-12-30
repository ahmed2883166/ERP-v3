"""مسارا بند الكشف المعلّق: رسوم في فترة مقفلة وإيداع بلا مسار (بند ٥٢).

قبل الإصلاح: بند رسوم بتاريخ في فترة مقفلة كان يُرفض ترحيله، والبند الموجب
لم يكن له أي مسار — فيبقى البند غير مطابَق بلا مخرج والمطابقة لا تكتمل.
الآن: القيد يُرحَّل في أول يوم مفتوح بعد تاريخ البند (والتاريخ الأصلي محفوظ
في الوصف والتدقيق)، والبند الموجب يُرحَّل على ربط «إيرادات/فروق بنكية».
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, JournalEntry
from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import Period
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount

from .models import BankReconciliation
from .services import (
    add_statement_line,
    compute_summary,
    create_bank_fee_from_line,
    create_bank_income_from_line,
)


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class BankLinePathTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
        )

    def _recon(self, year, month, balance="100000"):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
        )

    def _close_2025(self):
        Period.objects.filter(fiscal_year__company=self.company, start_date__year=2025).update(is_closed=True)

    def test_fee_line_in_closed_period_posts_in_first_open_day(self):
        self._close_2025()
        recon = self._recon(2025, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2025, 3, 10), description="رسم كشف", amount=Decimal("-500")
        )

        entry = create_bank_fee_from_line(recon=recon, line=line)

        entry.refresh_from_db()
        self.assertEqual(entry.entry_date, datetime.date(2026, 1, 1), "أول يوم مفتوح بعد تاريخ البند")
        self.assertIn("2025-03-10", entry.description, "تاريخ البند الأصلي محفوظ في الوصف")
        line.refresh_from_db()
        self.assertEqual(line.matched_entry_id, entry.pk, "البند يُطابَق فلا يبقى معلّقًا")
        summary = compute_summary(recon)
        self.assertEqual(summary["statement_lines"][0]["unmatched_amount"], Decimal("0.00"))

    def test_fee_line_in_open_period_keeps_its_date(self):
        recon = self._recon(2026, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 10), description="رسم كشف", amount=Decimal("-500")
        )

        entry = create_bank_fee_from_line(recon=recon, line=line)

        entry.refresh_from_db()
        self.assertEqual(entry.entry_date, datetime.date(2026, 3, 10))
        self.assertEqual(gl_balance(self.company, "6010"), Decimal("500.00"))

    def test_positive_line_posts_as_bank_income(self):
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.bank_income_account = get_account(self.company, "4200")
        settings.save()
        recon = self._recon(2026, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 12), description="إيداع بنكي", amount=Decimal("500")
        )

        entry = create_bank_income_from_line(recon=recon, line=line)

        entry.refresh_from_db()
        self.assertEqual(entry.source_type, "bank_income")
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("-500.00"))
        line.refresh_from_db()
        self.assertEqual(line.matched_entry_id, entry.pk)
        self.assertEqual(compute_summary(recon)["statement_lines"][0]["unmatched_amount"], Decimal("0.00"))

    def test_positive_line_without_mapping_is_refused(self):
        # الحساب الافتراضي (4200) بقى مربوطًا عند بذر دليل شركة جديدة، فالاختبار
        # يفصل الربط صراحةً ليقيس حالته: إيداع بنكي بلا حساب إيراد بنكي.
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.bank_income_account = None
        settings.save(update_fields=["bank_income_account"])
        recon = self._recon(2026, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 12), description="إيداع", amount=Decimal("500")
        )

        with self.assertRaisesMessage(ValueError, "إيرادات/فروق بنكية"):
            create_bank_income_from_line(recon=recon, line=line)
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="bank_income").count(), 0)

    def test_negative_line_still_refused_on_income_path(self):
        recon = self._recon(2026, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 12), description="سحب", amount=Decimal("-500")
        )
        with self.assertRaisesMessage(ValueError, "ليس إيداعًا"):
            create_bank_income_from_line(recon=recon, line=line)

    def test_partial_income_on_moved_date_keeps_remaining_in_difference(self):
        """بند ١٠٠ مرحّل في فترة لاحقة وإيراد ٥٠: الـ٥٠ الباقية تظهر في الفرق."""
        self._close_2025()
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.bank_income_account = get_account(self.company, "4200")
        settings.save()
        recon = self._recon(2025, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2025, 3, 12), description="إيداع", amount=Decimal("100")
        )

        entry = create_bank_income_from_line(recon=recon, line=line, amount=Decimal("50"))

        entry.refresh_from_db()
        self.assertEqual(entry.entry_date, datetime.date(2026, 1, 1))
        line.refresh_from_db()
        self.assertIsNone(line.matched_entry_id, "البند ليس مقفولًا بالكامل")
        row = next(r for r in compute_summary(recon)["statement_lines"] if r["id"] == line.pk)
        self.assertEqual(row["unmatched_amount"], Decimal("50.00"), "الباقي لا يختفي من المطابقة")
        self.assertGreater(abs(row["unmatched_amount"]), 0, "البند يبقى جزئيًا لا مقفولًا")

    def test_partial_fee_on_moved_date_keeps_remaining_in_difference(self):
        self._close_2025()
        recon = self._recon(2025, 3)
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2025, 3, 10), description="رسم كشف", amount=Decimal("-500")
        )

        create_bank_fee_from_line(recon=recon, line=line, amount=Decimal("200"))

        row = next(r for r in compute_summary(recon)["statement_lines"] if r["id"] == line.pk)
        self.assertEqual(row["unmatched_amount"], Decimal("-300.00"))
