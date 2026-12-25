"""تاريخ عكس يسبق الأصل: رفض افتراضي. وقيد قديم غير متوازن: امتصاص مُسجَّل.

٣٨. تاريخ عكس صريح يسبق تاريخ القيد الأصلي كان يمرّ بلا اعتراض، فيظهر
    العكس في الأستاذ قبل الأصل ويُفسد رصيد الخزينة كما في ذلك التاريخ.
    القاعدة الآن: رفض، والمسار الذي يحتاجه فعلًا يمرّر
    allow_earlier_than_original ويسمّي سببه.

٣٩. قيد قديم غير متوازن (خلل تقريب سبق حارس post_journal) كان يُعكس
    بامتصاص الفرق في أكبر سطر بلا تسجيل: لا يُعرف أي سطر تحمّل الفرق
    ولا كم كان. الآن يُفضَّل سطر بلا مبلغ عملة أجنبية (الفرق فرق في
    العملة الأساسية) ويُكتب الامتصاص في تفاصيل التدقيق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, post_journal, reverse_journal, seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name

TODAY = datetime.date(2026, 6, 20)


@override_settings(TEST_TODAY=TODAY)
class BackdatedReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        create_fiscal_year(self.company, 2026)
        self.entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 10),
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )

    def test_explicit_date_before_the_original_is_refused(self):
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ القيد الأصلي"):
            reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2026, 6, 1))
        self.assertFalse(JournalEntry.objects.filter(reversal_of=self.entry).exists())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.POSTED)

    def test_future_reversal_date_is_refused(self):
        """بعد فتح entry_date في الشاشات: تاريخ مستقبلي مرفوض مثل بقية المستندات."""
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2026, 7, 1))
        self.assertFalse(JournalEntry.objects.filter(reversal_of=self.entry).exists())

    def test_named_exception_allows_an_earlier_date(self):
        reversal = reverse_journal(
            self.entry,
            created_by=self.user,
            entry_date=datetime.date(2026, 6, 1),
            allow_earlier_than_original=True,
        )
        self.assertEqual(reversal.entry_date, datetime.date(2026, 6, 1))

    def test_same_day_reversal_is_not_treated_as_backdated(self):
        reversal = reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2026, 6, 10))
        self.assertEqual(reversal.entry_date, datetime.date(2026, 6, 10))


@override_settings(TEST_TODAY=TODAY)
class UnbalancedLegacyEntryReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        create_fiscal_year(self.company, 2026)
        self.entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 10),
            description="قيد قديم غير متوازن",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )
        # خلل تقريب قديم: سطر الإيراد دائن 99.99 بدل 100 (فرق 0.01).
        JournalLine.objects.filter(entry=self.entry, account=get_account(self.company, "4000")).update(
            credit=Decimal("99.99")
        )

    def test_reversal_absorbs_the_difference_and_balances(self):
        reversal = reverse_journal(self.entry, created_by=self.user)
        debit = sum((line.debit for line in reversal.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in reversal.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)
        self.assertEqual(debit, Decimal("100"))

    def test_absorption_is_written_to_the_audit_details(self):
        reversal = reverse_journal(self.entry, created_by=self.user)
        audit = (
            AuditLog.objects.filter(company=self.company, action="reverse", object_id=self.entry.pk)
            .order_by("-id")
            .first()
        )
        absorbed = audit.details.get("rounding_absorbed")
        self.assertIsNotNone(absorbed)
        self.assertEqual(absorbed["imbalance"], "-0.01")  # الفرق موقَّع: مدين − دائن
        self.assertEqual(absorbed["amount_before"], "99.99")
        self.assertEqual(absorbed["amount_after"], "100.00")
        # قيود الجنيه تحمل مبلغ العملة الأجنبية مساويًا للأساسي، فكل
        # السطور عليها fc والسطر المختار يحملها — يُعلَم بذلك في التدقيق.
        self.assertTrue(absorbed["line_had_foreign_currency"])
        self.assertEqual(audit.details.get("reversed_by"), reversal.number)
