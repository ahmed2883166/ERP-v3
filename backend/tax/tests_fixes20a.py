"""fixes20 A: منع ترحيل قيد بتاريخ داخل فترة إقرار قيمة مضافة مقدَّم."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import FILED_PERIOD_EXEMPT_SOURCES, post_journal
from tax.models import VatReturn
from tax.services import assert_period_not_filed
from tax.tests import VatReturnTests


class FiledVatPeriodBlockTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_key=f"{self.today:%Y-%m}",
            period_start=self.month_start,
            period_end=self.month_end,
            status=VatReturn.Status.SUBMITTED,
        )

    def _post(self, **kwargs):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد اختبار فترة مقدَّمة",
            lines=[
                {"account": "1000", "debit": Decimal("10"), "credit": Decimal("0")},
                {"account": "2100", "debit": Decimal("0"), "credit": Decimal("10")},
            ],
            created_by=self.user,
            **kwargs,
        )

    def test_posting_inside_submitted_period_blocked(self):
        with self.assertRaises(ValidationError) as ctx:
            self._post()
        self.assertIn(self.vat.period_key, str(ctx.exception))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_draft_period_does_not_block(self):
        VatReturn.objects.filter(pk=self.vat.pk).update(status=VatReturn.Status.DRAFT)
        entry = self._post()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_exempt_sources_pass(self):
        for source_type in sorted(FILED_PERIOD_EXEMPT_SOURCES):
            with self.subTest(source_type=source_type):
                entry = self._post(source_type=source_type)
                self.assertEqual(entry.source_type, source_type)

    def test_check_flag_bypasses(self):
        entry = self._post(check_filed_vat_period=False)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_allow_vat_return_exception_and_fallback_label(self):
        # استثناء الإقرار نفسه لا يحجبه، وغياب period_key يستخدم YYYY-MM.
        VatReturn.objects.filter(pk=self.vat.pk).update(period_key="")
        self.vat.refresh_from_db()
        assert_period_not_filed(self.company, self.today, allow_vat_return=self.vat)
        with self.assertRaises(ValidationError) as ctx:
            assert_period_not_filed(self.company, self.today)
        self.assertIn(f"{self.month_start:%Y-%m}", str(ctx.exception))
