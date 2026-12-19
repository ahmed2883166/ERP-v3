"""M-020 — حارس ميزانية المشروع: تحذير افتراضيًا، ومنع اختياري بصلاحية تجاوز.

ملف مستقل عشان باتش M-020 يطبق لوحده على أي ترتيب مع بقية باتشات المقاولات.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from .services import create_direct_expense
from .tests_con1_fixes import ContractingCon1Tests

TODAY = datetime.date(2026, 12, 19)


class _Fixtures:
    setUp = ContractingCon1Tests.setUp


@override_settings(TEST_TODAY=TODAY)
class ProjectBudgetGuardTests(_Fixtures, TestCase):
    """M-020 — الميزانية: تحذير افتراضيًا، ومنع اختياري بصلاحية تجاوز."""

    def setUp(self):
        super().setUp()
        from audit.models import AuditLog

        self.AuditLog = AuditLog
        # ميزانية المشروع ١٠٠٠ والمصروف المطلوب ٢٠٠٠ = تجاوز واضح.
        self.project.budget = D("1000")
        self.project.save(update_fields=["budget"])

    def _expense(self, user=None):
        return create_direct_expense(
            company=self.company,
            branch=self.branch,
            project=self.project,
            treasury_account=self.cash,
            description="خرسانة",
            amount=D("2000"),
            expense_date=TODAY,
            user=user or self.user,
        )

    def test_warning_mode_lets_the_expense_through_and_audits_it(self):
        self._expense()
        log = self.AuditLog.objects.get(resource_type="project", action="budget_override")
        self.assertEqual(log.details["budget"], "1000.00")
        self.assertEqual(log.details["amount"], "2000.00")
        self.assertFalse(log.details["blocked_mode"])

    def test_block_mode_refuses_without_the_override_permission(self):
        self.company.block_over_budget_expense = True
        self.company.save(update_fields=["block_over_budget_expense"])
        # مستخدم بلا أي دور: لا يحمل صلاحية تجاوز الميزانية.
        from core.models import User

        plain = User.objects.create_user(
            username="plain-budget", password="x", company=self.company, branch=self.branch
        )
        with self.assertRaisesMessage(ValueError, "تمنع الصرف فوق الميزانية"):
            self._expense(plain)
        self.assertFalse(self.AuditLog.objects.filter(action="budget_override").exists())

    def test_block_mode_passes_with_the_override_permission(self):
        from permissions.models import Permission, RolePermission

        self.company.block_over_budget_expense = True
        self.company.save(update_fields=["block_over_budget_expense"])
        permission = Permission.objects.get(module__code="budgets", action="override")
        RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self._expense(self.approver)
        log = self.AuditLog.objects.get(resource_type="project", action="budget_override")
        self.assertTrue(log.details["blocked_mode"])
        self.assertTrue(log.details["override_used"])

    def test_spending_inside_the_budget_logs_nothing(self):
        self.project.budget = D("100000")
        self.project.save(update_fields=["budget"])
        self._expense()
        self.assertFalse(self.AuditLog.objects.filter(action="budget_override").exists())

    def test_cost_report_flags_the_overrun(self):
        from .services import project_cost_report

        self._expense()
        report = project_cost_report(self.project)
        self.assertTrue(report["over_budget"])
        self.assertEqual(report["budget_variance"], D("-1000.00"))
