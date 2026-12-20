"""بند ٢١ (قرار ٢٠ ديسمبر ٢٠٢٦): إعادة فتح سنة بعدها نشاط بأثر رجعي.

القاعدة: إعادة فتح سنة بعدها قيود مرحّلة تغيّر أرصدة سنوات لاحقة، فتحتاج
سببًا مكتوبًا إلزاميًا + صلاحية مدير مالي أو أعلى + تسجيل السبب في التدقيق.
سنة بلا نشاط لاحق تُفتح كما كانت (بلا سبب) فلا تتعطّل الحالات العادية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.services import post_journal
from accounting.tests import make_company
from audit.models import AuditLog
from core.services import create_fiscal_year
from permissions.services import assign_role, seed_default_roles


def _activity(company, day, amount="100"):
    post_journal(
        company=company,
        entry_date=day,
        description="نشاط اختبار",
        lines=[
            {"account": "1000", "debit": Decimal(amount)},
            {"account": "4000", "credit": Decimal(amount)},
        ],
    )


class ReopenLaterActivityTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.roles = seed_default_roles(self.company)
        self.fy = create_fiscal_year(self.company, 2024)
        _activity(self.company, datetime.date(2024, 6, 15))
        close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()

    def _manager(self, username, role_code):
        from core.models import User

        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.company.branches.filter(is_main=True).first(),
        )
        assign_role(user, self.roles[role_code], self.company, self.company.branches.filter(is_main=True).first())
        return user

    def test_reopen_without_later_activity_needs_no_reason(self):
        reopened = reopen_fiscal_year(self.company, self.fy, user=self.user)
        self.assertFalse(reopened.is_closed)

    def test_later_activity_requires_written_reason(self):
        create_fiscal_year(self.company, 2025)
        _activity(self.company, datetime.date(2025, 3, 10))
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            reopen_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)

    def test_later_activity_requires_finance_manager_role(self):
        create_fiscal_year(self.company, 2025)
        _activity(self.company, datetime.date(2025, 3, 10))
        accountant = self._manager("acc1", "accountant")
        with self.assertRaisesMessage(ValueError, "مدير مالي"):
            reopen_fiscal_year(self.company, self.fy, user=accountant, reason="تصحيح قيد إقفال")

    def test_finance_manager_with_reason_reopens_and_logs_the_reason(self):
        create_fiscal_year(self.company, 2025)
        _activity(self.company, datetime.date(2025, 3, 10))
        manager = self._manager("mgr1", "finance_manager")
        reopened = reopen_fiscal_year(self.company, self.fy, user=manager, reason="خطأ في تصنيف مصروف إقفال")
        self.assertFalse(reopened.is_closed)
        log = (
            AuditLog.objects.filter(company=self.company, resource_type="fiscal_year", action="reopen")
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertIn("خطأ في تصنيف مصروف إقفال", str(log.details))
        self.assertTrue(log.details.get("retroactive"))
