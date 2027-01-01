"""دفعة 16 — قرارات الإقفال والقيود اليدوية.

1) إقفال سنة مالية قبل نهايتها: مرفوض افتراضيًا برسالة واضحة، ومسموح
   فقط بمعامل صريح allow_early_close ومن مشرف عام.
2) القيد اليدوي على حساب رقابي: مسموح (لا يُمنع) لكن يُسجَّل تحذير في
   سجل التدقيق باسم الحساب والدفتر الفرعي الذي يطابقه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone

from accounting.closing import close_fiscal_year, preview_close
from accounting.services import get_or_create_account, post_journal
from audit.models import AuditLog
from core.services import create_fiscal_year
from modules.tests import make_company


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class EarlyFiscalYearCloseTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.year = timezone.localdate().year
        self.fy = self.company.fiscal_years.filter(start_date__year=self.year).first()
        if self.fy is None:
            self.fy = create_fiscal_year(self.company, self.year)

    def test_early_close_rejected_by_default(self):
        self.assertGreaterEqual(self.fy.end_date, timezone.localdate())
        with self.assertRaisesMessage(ValueError, "لم تنتهِ بعد"):
            close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertFalse(self.fy.is_closed)

    def test_preview_flags_early_close_as_blocker(self):
        data = preview_close(self.company, self.fy)
        self.assertFalse(data["can_close"])
        kinds = [b["kind"] for b in data["blockers"]]
        self.assertIn("early_close", kinds)

    def test_early_close_needs_superuser_even_with_flag(self):
        with self.assertRaises(ValueError):
            close_fiscal_year(self.company, self.fy, user=self.user, allow_early_close=True)
        self.fy.refresh_from_db()
        self.assertFalse(self.fy.is_closed)

    def test_superuser_can_close_early_with_explicit_flag(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        # شرط التست: السنة المقفلة هي الأقدم. سنوات أقدم تأتي الآن من إعداد
        # الشركة (عبور رأس السنة) فتزيلها التست صراحةً.
        from core.models import FiscalYear

        FiscalYear.objects.filter(company=self.company, start_date__lt=self.fy.start_date).delete()
        fy, entry = close_fiscal_year(self.company, self.fy, user=self.user, allow_early_close=True)
        self.assertTrue(fy.is_closed)
        logged = AuditLog.objects.filter(resource_type="fiscal_year", action="close", object_id=fy.pk).latest("id")
        self.assertTrue(logged.details.get("early_close"))


class ManualControlAccountWarningTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()

    def _post(self, debit_code, credit_code, amount="100"):
        return post_journal(
            company=self.company,
            entry_date=timezone.localdate(),
            description="قيد يدوي — اختبار حساب رقابي",
            lines=[
                {"account": get_or_create_account(self.company, debit_code), "debit": Decimal(amount)},
                {"account": get_or_create_account(self.company, credit_code), "credit": Decimal(amount)},
            ],
            source_type="",
            source_id="",
            created_by=self.user,
        )

    def test_manual_entry_on_control_account_is_allowed_and_warned(self):
        entry = self._post("1100", "4200")
        self.assertEqual(entry.status, "POSTED")
        warning = AuditLog.objects.filter(resource_type="journal_entry", object_id=entry.pk, action="warn").first()
        self.assertIsNotNone(warning)
        self.assertEqual(warning.details["event"], "manual_entry_on_control_account")
        codes = [line["account_code"] for line in warning.details["lines"]]
        self.assertIn("1100", codes)

    def test_manual_entry_off_control_accounts_has_no_warning(self):
        entry = self._post("6000", "4200")
        self.assertFalse(
            AuditLog.objects.filter(resource_type="journal_entry", object_id=entry.pk, action="warn").exists()
        )

    def test_document_entry_on_control_account_has_no_warning(self):
        """قيد مستند (له مصدر) يمسّ الحساب الرقابي بطبيعته — لا تحذير."""
        entry = post_journal(
            company=self.company,
            entry_date=timezone.localdate(),
            description="قيد مستند — اختبار",
            lines=[
                {"account": get_or_create_account(self.company, "1100"), "debit": Decimal("100")},
                {"account": get_or_create_account(self.company, "4000"), "credit": Decimal("100")},
            ],
            source_type="sales_invoice",
            source_id="1",
            created_by=self.user,
        )
        self.assertFalse(
            AuditLog.objects.filter(resource_type="journal_entry", object_id=entry.pk, action="warn").exists()
        )
