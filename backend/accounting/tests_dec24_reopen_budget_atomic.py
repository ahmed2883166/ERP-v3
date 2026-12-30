"""بندا ١٩ و٣٨ (تقرير الست سنوات) — إعادة فتح سنة مالية.

٣٨: `reopen_fiscal_year` كانت تستدعي `select_for_update` بلا معاملة
محيطة، فأي استدعاء برمجي أو من أمر إداري يرفع `TransactionManagementError`
(من الواجهة كان يمر لأن `ATOMIC_REQUESTS=True` فقط). الآن الدالة تفتح
معاملتها بنفسها، فالفتح يثبت أو يتراجع كوحدة واحدة.

١٩: عكس قيد الإقفال يردّ أرصدة المصروفات إلى داخل السنة، فقد يمرّ على سطر
موازنة معتمد فيرفع حاجز التأكيد. المطلوب سلوك واضح: إعادة الفتح ترفض
برسالة تسمّي الحساب والموازنة والمبلغ (لا انهيار)، ولا يبقى نصف عمل
مرحّلًا؛ والمسار الإداري الصريح `confirm_budget_overrun=True` يمرّر
التأكيد فيعود الفتح ممكنًا ويُسجَّل التأكيد في التدقيق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, TransactionTestCase

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.models import JournalEntry
from accounting.services import (
    BudgetOverrunConfirmationRequired,
    get_account,
    post_journal,
)
from accounting.tests import make_company
from audit.models import AuditLog
from budgets.models import BudgetLine
from core.services import create_fiscal_year


class ReopenOutsideTransactionTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    """بند ٣٨: إعادة الفتح تعمل بلا معاملة محيطة (سكربت/أمر إداري)."""

    def test_reopen_outside_a_transaction_reaches_its_own_verdict(self):
        company, _user = make_company()
        fiscal_year = create_fiscal_year(company, 2024)

        # قبل الإصلاح: TransactionManagementError من select_for_update.
        # بعده: الحكم المنطقي — السنة ليست مقفلة.
        with self.assertRaisesMessage(ValueError, "ليست مقفلة"):
            reopen_fiscal_year(company, fiscal_year)


class ReopenBudgetOverrunTests(TestCase):
    """بند ١٩: عكس قيد الإقفال فوق موازنة معتمدة يرفض بوضوح، وبالتأكيد يمرّ."""

    def setUp(self):
        self.company, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        # سطر أساس سنوي: يحرس كل شهور السنة، ومنه يمرّ عكس قيد الإقفال
        # المؤرخ بنهاية السنة (ديسمبر).
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=12,
            amount=Decimal("2000"),
            control_basis="annual",
        )
        # مصروف ٢٩٧٠٠ فوق موازنة ٢٠٠٠ — يُرحَّل بتأكيد صريح (حالة قائمة مشروعة).
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 15),
            description="مصروف يتجاوز الموازنة المعتمدة",
            lines=[
                {"account": self.expense, "debit": Decimal("29700")},
                {"account": self.cash, "credit": Decimal("29700")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        self.fy, self.closing_entry = close_fiscal_year(self.company, self.fy, user=self.user)
        self.assertIsNotNone(self.closing_entry)

    def test_reopen_refuses_clearly_and_leaves_nothing_half_done(self):
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        with self.assertRaises(BudgetOverrunConfirmationRequired) as caught:
            reopen_fiscal_year(self.company, self.fy, user=self.user, reason="تصحيح قيد إقفال")

        warning = caught.exception.warnings[0]
        self.assertEqual(warning["account_code"], self.expense.code)
        self.assertEqual(warning["budget_amount"], Decimal("2000.00"))
        # الفعلي قبل العكس ٢٩٧٠٠ (المصروف الأصلي) وبعده ٥٩٤٠٠ — فوق ٢٠٠٠.
        self.assertEqual(warning["actual_after"], Decimal("59400.00"))
        # الرسالة تسمّي الحساب والمبلغ — لا انهيار ولا رسالة تقنية.
        self.assertIn(self.expense.name_ar, str(caught.exception))

        # لا نصف إعادة فتح: السنة باقية مقفلة وقيد الإقفال باقٍ مرحّلًا
        # ولا قيد عكس جديد.
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        self.assertEqual(self.fy.closing_entry_id, self.closing_entry.pk)
        self.closing_entry.refresh_from_db()
        self.assertEqual(self.closing_entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_reopen_with_explicit_confirmation_passes_and_is_audited(self):
        with self.captureOnCommitCallbacks(execute=True):
            reopened = reopen_fiscal_year(
                self.company,
                self.fy,
                user=self.user,
                reason="تصحيح قيد إقفال",
                confirm_budget_overrun=True,
            )

        self.assertFalse(reopened.is_closed)
        self.assertIsNone(reopened.closing_entry_id)
        self.closing_entry.refresh_from_db()
        self.assertEqual(self.closing_entry.status, JournalEntry.Status.REVERSED)
        # قيد العكس موجود ومربوط بالأصل، والتأكيد مسجّل في التدقيق.
        reversal = JournalEntry.objects.get(company=self.company, reversal_of=self.closing_entry)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertTrue(AuditLog.objects.filter(company=self.company, action="confirm_budget_overrun").exists())
        reopen_log = AuditLog.objects.get(company=self.company, action="reopen", resource_type="fiscal_year")
        self.assertEqual(reopen_log.details["reason"], "تصحيح قيد إقفال")
