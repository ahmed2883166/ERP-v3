"""بند ٨٧ (تقرير ١٦ ديسمبر): مركز التكلفة على المستندات التشغيلية.

الناقص كان أن المستندات التشغيلية لا تحمل مركز تكلفة، فالمصروف يُقيَّد على
حساب تحليلي (6xxx) بلا مركز ويخرج من تقرير المصروفات حسب المركز.

القاعدة المعتمدة (مراجعة #229): الحقل اختياري، والإلزام إعداد شركة
`require_cost_center_on_expense` مطفّي افتراضيًا — لا إجبار لمجرد وجود مراكز
نشطة. عند تفعيله يُطلب المركز على مستندات المصروف مع وراثة مركز المشروع.
"""

import datetime
import uuid
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.models import DirectExpense, Project
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from cost_centers.models import CostCenter
from cost_centers.services import (
    assert_expense_cost_center,
    cost_centers_in_use,
    is_analytical_expense_account,
    require_cost_center,
)
from hr.models import Employee
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from petty_cash.services import add_expense, create_fund
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def make_company(activity="contracting"):
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, activity)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"admin-{uuid.uuid4().hex[:8]}",
        password="secret123",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user, roles


class CostCenterRuleTests(TestCase):
    """القاعدة نفسها، بلا مستندات (مراجعة #229)."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.expense = get_account(self.company, "6300")
        self.asset = get_account(self.company, "1000")

    def test_setting_is_off_by_default(self):
        self.assertFalse(require_cost_center(self.company))
        assert_expense_cost_center(self.company, self.expense, None)  # لا يرفع

    def test_active_centers_alone_do_not_require_a_center(self):
        CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        self.assertTrue(cost_centers_in_use(self.company))
        self.assertFalse(require_cost_center(self.company))
        assert_expense_cost_center(self.company, self.expense, None)  # لا يرفع

    def test_setting_on_requires_center_on_analytical_account(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        with self.assertRaises(ValueError) as ctx:
            assert_expense_cost_center(self.company, self.expense, None)
        self.assertIn("مركز التكلفة مطلوب", str(ctx.exception))

    def test_setting_on_does_not_require_center_on_asset_account(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        self.assertFalse(is_analytical_expense_account(self.asset))
        assert_expense_cost_center(self.company, self.asset, None)

    def test_inactive_center_rejected_early_with_clear_message(self):
        center = CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ", is_active=False)
        with self.assertRaises(ValueError) as ctx:
            assert_expense_cost_center(self.company, self.expense, center)
        message = str(ctx.exception)
        self.assertIn("معطّل", message)
        self.assertIn("مركزًا نشطًا", message)

    def test_center_on_non_expense_account_rejected_early(self):
        center = CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        with self.assertRaises(ValueError) as ctx:
            assert_expense_cost_center(self.company, self.asset, center)
        self.assertIn("6xxx", str(ctx.exception))

    def test_center_from_another_company_rejected(self):
        other_company, *_ = make_company()
        foreign = CostCenter.objects.create(company=other_company, code="X", name="خارجي")
        with self.assertRaises(ValueError) as ctx:
            assert_expense_cost_center(self.company, self.expense, foreign)
        self.assertIn("لا ينتمي إلى هذه الشركة", str(ctx.exception))


class DirectExpenseCostCenterTests(TestCase):
    """المصروف المباشر (6300) — أول مستندات المرحلة ١."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("50000"),
        )
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        project = self.client.post(
            "/api/contracting/projects/",
            {"name": "موقع أ", "client": customer.pk, "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(project.status_code, 201, project.content)
        self.project_id = project.data["id"]
        self.today = str(datetime.date.today())

    def _post(self, **extra):
        body = {
            "branch": self.branch.pk,
            "project": self.project_id,
            "treasury_account": self.cash.pk,
            "description": "نقل معدات",
            "amount": "3000",
            "expense_date": self.today,
            "confirm_negative_treasury": True,
        }
        body.update(extra)
        return self.client.post("/api/contracting/direct-expenses/", body, format="json")

    def test_required_when_company_setting_is_on(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        resp = self._post()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مركز التكلفة مطلوب", str(resp.data.get("detail", "")))

    def test_saved_on_the_expense_journal_line(self):
        center = CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        resp = self._post(cost_center=center.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["cost_center"], center.pk)
        expense = DirectExpense.objects.get(pk=resp.data["id"])
        line = expense.treasury_transaction.journal_entry.lines.filter(account__code="6300").first()
        self.assertIsNotNone(line, "سطر 6300 غير موجود")
        self.assertEqual(line.cost_center_id, center.pk)

    def test_not_required_when_setting_is_off(self):
        # مراكز نشطة موجودة، لكن الإلزام مطفّي: المصروف يمر بلا مركز
        # (مراجعة #229 — لا إجبار لمجرد وجود مراكز).
        CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data["cost_center"])

    def test_inherits_project_cost_center_when_setting_is_on(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        center = CostCenter.objects.create(company=self.company, code="CC1", name="موقع أ")
        Project.objects.filter(pk=self.project_id).update(cost_center=center)
        resp = self._post()  # بلا مركز في الطلب — يُورَّث من المشروع
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["cost_center"], center.pk)

    def test_rejected_request_does_not_create_the_expense_account(self):
        # الملاحظة ٣ في مراجعة #229: الطلب المرفوض كان يُنشئ 6300 كأثر جانبي.
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="6300").delete()
        resp = self._post()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(
            ChartOfAccount.objects.filter(company=self.company, code="6300").exists(),
            "طلب مرفوض أنشأ حساب 6300 في الدليل",
        )

    def test_center_from_another_company_rejected(self):
        other_company, *_ = make_company()
        foreign = CostCenter.objects.create(company=other_company, code="X", name="خارجي")
        resp = self._post(cost_center=foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)


class PettyCashCostCenterTests(TestCase):
    """مصروف صندوق النثريات (حساب مصروف 6xxx) — المرحلة ١."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        self.fund = create_fund(
            company=self.company,
            name="صندوق المكتب",
            code="PC-01",
            custodian=self.employee,
            approved_amount="10000",
            initial_funding_amount="10000",
            funding_treasury_account=self.cash,
            funding_date=datetime.date(2026, 1, 5),
        )
        self.expense_account = get_account(self.company, "6000")

    def _expense(self, **extra):
        params = dict(
            expense_account=self.expense_account,
            amount="1000",
            description="قرطاسية",
            receipt_ref="إيصال 1",
            expense_date=datetime.date(2026, 1, 10),
        )
        params.update(extra)
        return add_expense(self.fund, **params)

    def test_required_when_company_setting_is_on(self):
        from django.core.exceptions import ValidationError

        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        CostCenter.objects.create(company=self.company, code="CC1", name="إداري")
        with self.assertRaises(ValidationError) as ctx:
            self._expense()
        self.assertIn("مركز التكلفة مطلوب", str(ctx.exception))

    def test_passed_to_the_journal_line(self):
        center = CostCenter.objects.create(company=self.company, code="CC1", name="إداري")
        expense = self._expense(cost_center=center)
        self.assertEqual(expense.cost_center_id, center.pk)
        line = expense.journal.lines.filter(account=self.expense_account).first()
        self.assertIsNotNone(line)
        self.assertEqual(line.cost_center_id, center.pk)

    def test_not_required_when_setting_is_off(self):
        CostCenter.objects.create(company=self.company, code="CC1", name="إداري")
        expense = self._expense()
        self.assertIsNone(expense.cost_center_id)


class CompanySettingApiTests(TestCase):
    """إعداد الشركة معروض في الـAPI ويُقرأ ويُعدَّل (مراجعة #229)."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_setting_is_readable_and_writable(self):
        url = f"/api/core/companies/{self.company.pk}/"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["require_cost_center_on_expense"])

        resp = self.client.patch(url, {"require_cost_center_on_expense": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertTrue(self.company.require_cost_center_on_expense)
        self.assertTrue(resp.data["require_cost_center_on_expense"])

    def test_setting_can_be_switched_back_off(self):
        self.company.require_cost_center_on_expense = True
        self.company.save(update_fields=["require_cost_center_on_expense"])
        resp = self.client.patch(
            f"/api/core/companies/{self.company.pk}/",
            {"require_cost_center_on_expense": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertFalse(self.company.require_cost_center_on_expense)
