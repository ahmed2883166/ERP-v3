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
    def setUp(self):
        # العقد بنسبة محجوز ٠ لأن هذه التستات لا تختبر المحجوز: المستخلص
        # هنا بنسبة ٠ (حارس بند ٦٩ يرفض نسبة أقل من نسبة العقد).
        ContractingCon1Tests.setUp(self)
        self.contract.retention_rate = D("0")
        self.contract.save(update_fields=["retention_rate"])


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


@override_settings(TEST_TODAY=TODAY)
class LatePenaltyTests(_Fixtures, TestCase):
    """M-019 — غرامة تأخير يومية بسقف، تُخصم من إيراد المستخلص."""

    def setUp(self):
        super().setUp()
        from .models import BillingLine, ProgressBilling

        self.BillingLine = BillingLine
        self.ProgressBilling = ProgressBilling
        self.contract.amount = D("100000")
        self.contract.end_date = datetime.date(2026, 6, 30)  # التسليم المتفق عليه
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(update_fields=["amount", "end_date", "late_penalty_rate", "late_penalty_cap_pct"])

    def _billing(self, billing_date=datetime.date(2026, 7, 10)):
        billing = self.ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=billing_date,
            retention_rate=D("0"),
            tax_rate=D("14"),
        )
        self.BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D("40"), unit_price=D("1000")
        )
        return billing

    def test_ten_days_late_deducts_five_percent_of_the_contract_from_revenue(self):
        from .services import approve_billing, late_penalty_for

        self.contract.actual_delivery_date = datetime.date(2026, 7, 10)  # ١٠ أيام تأخير
        self.contract.save(update_fields=["actual_delivery_date"])
        info = late_penalty_for(self.contract, datetime.date(2026, 7, 10))
        self.assertEqual(info["days"], 10)
        self.assertEqual(info["amount"], D("5000.00"))  # 0.5% × 10 × 100,000

        approved = approve_billing(self._billing().pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.late_penalty_amount, D("5000.00"))
        self.assertEqual(approved.amount, D("35000.00"))  # 40,000 − 5,000
        self.assertEqual(approved.tax_total, D("4900.00"))  # 14% على 35,000 لا 40,000

    def test_penalty_is_capped_at_ten_percent_of_the_contract(self):
        from .services import approve_billing, late_penalty_for

        self.contract.actual_delivery_date = datetime.date(2026, 12, 19)  # ١٧٢ يومًا
        self.contract.save(update_fields=["actual_delivery_date"])
        info = late_penalty_for(self.contract, datetime.date(2026, 12, 19))
        self.assertTrue(info["capped"])
        self.assertEqual(info["amount"], D("10000.00"))  # السقف 10%

        approved = approve_billing(
            self._billing(datetime.date(2026, 12, 19)).pk, company=self.company, actor=self.approver
        )
        self.assertEqual(approved.late_penalty_amount, D("10000.00"))

    def test_no_agreed_delivery_date_means_no_penalty(self):
        from .services import approve_billing

        self.contract.end_date = None
        self.contract.save(update_fields=["end_date"])
        approved = approve_billing(self._billing().pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.late_penalty_amount, D("0"))
        self.assertEqual(approved.amount, D("40000.00"))

    def test_delivered_on_time_means_no_penalty(self):
        from .services import approve_billing

        self.contract.actual_delivery_date = datetime.date(2026, 6, 30)
        self.contract.save(update_fields=["actual_delivery_date"])
        approved = approve_billing(self._billing().pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.late_penalty_amount, D("0"))

    def test_penalty_larger_than_the_billing_is_settled_separately(self):
        from .services import approve_billing, late_penalty_outstanding

        self.contract.amount = D("1000000")
        self.contract.actual_delivery_date = datetime.date(2026, 12, 19)
        self.contract.save(update_fields=["amount", "actual_delivery_date"])
        approved = approve_billing(
            self._billing(datetime.date(2026, 12, 19)).pk, company=self.company, actor=self.approver
        )
        # الغرامة (سقف 10% = 100,000) أكبر من المستخلص (40,000): لا تُخصم فيه
        # ولا يُرفض — الباقي يبقى مستحقًا ويُسوّى بمستند مستقل.
        self.assertEqual(approved.status, self.ProgressBilling.Status.APPROVED)
        # تُخصم قيمة المستخلص كلها (40,000) ويبقى 60,000 لتسوية مستقلة.
        self.assertEqual(approved.late_penalty_amount, D("40000.00"))
        self.assertEqual(approved.amount, D("0.00"))
        self.assertEqual(late_penalty_outstanding(self.contract, datetime.date(2026, 12, 19))["due"], D("60000.00"))
