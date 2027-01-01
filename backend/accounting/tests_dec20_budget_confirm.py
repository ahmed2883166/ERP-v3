"""بندا ١٦٥ و١٦٨ (٢٠ ديسمبر ٢٠٢٦).

١٦٥ — تأكيد تجاوز الموازنة كان علمًا في الطلب (`confirm_budget_overrun` أو
     الترويسة) يقبله الخادم من أي مستخدم يستطيع الترحيل، فتخطي سقف الموازنة
     لم يكن يحتاج صلاحية. الآن: التأكيد القادم من الطلب نفسه يحتاج
     `budgets:override`؛ التأكيد البرمجي (وسيط الخدمة) مسار كود لا طلب مستخدم.
     وبلا الصلاحية: 403 برمز `budget_overrun_confirmation_forbidden`، والقيد
     لا يُرحَّل.

١٦٨ — حارس تغيير كود/نوع الحساب كان يفحص قيود اليومية وحدها. حساب عليه سطر
     موازنة كان يمكن تغيير نوعه (مصروف ← أصل) فينقلب أساس المقارنة من حركة
     إلى رصيد ختامي بلا أثر. الآن يُرفض أيضًا.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import (
    BudgetOverrunConfirmationForbidden,
    BudgetOverrunConfirmationRequired,
    get_account,
    post_journal,
    seed_default_chart,
)
from budgets.models import BudgetLine
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

JOURNALS_URL = "/api/accounting/journals/"


def make_company_with_roles():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    return company, branch, roles


class BudgetOverrunPermissionTests(TestCase):
    """بند ١٦٥ — التخطي صلاحية، لا علم في الطلب."""

    def setUp(self):
        self.company, self.branch, self.roles = make_company_with_roles()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )
        # دور مخصص يرحّل القيود بلا budgets:override — الفصل بين «يقدر يرحّل»
        # و«يقدر يتخطى سقف الموازنة» هو موضوع البند.
        poster = Role.objects.create(company=self.company, code="poster", name_ar="مرحّل بلا تجاوز موازنة")
        for module_code, action in (
            ("accounting", "view"),
            ("accounting", "create"),
            ("accounting", "post"),
            ("budgets", "view"),
        ):
            RolePermission.objects.create(
                role=poster, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        self.sales_user = User.objects.create_user(
            username="poster", password="pass1234", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.sales_user, poster, self.company, self.branch)
        # مدير: يملك كل الصلاحيات ومنها budgets:override.
        self.admin_user = User.objects.create_user(
            username="boss", password="pass1234", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin_user, self.roles["admin"], self.company, self.branch)

    def _body(self, confirm=None):
        body = {
            "company": self.company.pk,
            "entry_date": "2026-01-15",
            "description": "مصروف فوق الموازنة",
            # الخزينة تبدأ صفرًا: تأكيد الرصيد السالب حتى يصل الحارس إلى
            # الموازنة نفسها (ترتيب الفحص: خزينة ثم موازنة).
            "confirm_negative_treasury": True,
            "lines": [
                {"account": self.expense.pk, "debit": "250", "credit": "0"},
                {"account": self.cash.pk, "debit": "0", "credit": "250"},
            ],
        }
        if confirm is not None:
            body["confirm_budget_overrun"] = confirm
        return body

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_confirm_without_override_permission_is_forbidden(self):
        resp = self._client(self.sales_user).post(JOURNALS_URL, self._body(confirm=True), format="json")

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(resp.data["code"], "budget_overrun_confirmation_forbidden")
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())

    def test_header_confirm_without_permission_is_forbidden(self):
        client = self._client(self.sales_user)
        resp = client.post(
            JOURNALS_URL,
            self._body(),
            format="json",
            HTTP_X_CONFIRM_BUDGET_OVERRUN="true",
        )

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())

    def test_without_confirm_the_warning_still_stops_the_posting(self):
        resp = self._client(self.sales_user).post(JOURNALS_URL, self._body(), format="json")

        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "budget_overrun_confirmation_required")

    def test_override_holder_can_confirm_and_post(self):
        resp = self._client(self.admin_user).post(JOURNALS_URL, self._body(confirm=True), format="json")

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(JournalEntry.objects.filter(company=self.company, status="POSTED").count(), 1)

    def test_programmatic_confirm_is_unchanged(self):
        # مسار الخدمة (استدعاء داخلي بعلم صريح) قرار كود لا طلب مستخدم.
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="ترحيل داخلي",
            lines=[
                {"account": self.expense, "debit": Decimal("250"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("250")},
            ],
            created_by=self.sales_user,
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_service_guard_still_raises_for_unconfirmed_request(self):
        with self.assertRaises(BudgetOverrunConfirmationRequired):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 1, 15),
                description="بلا تأكيد",
                lines=[
                    {"account": self.expense, "debit": Decimal("250"), "credit": Decimal("0")},
                    {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("250")},
                ],
                created_by=self.sales_user,
                confirm_negative_treasury=True,
                confirm_budget_overrun=False,
            )

    def test_forbidden_exception_exists_for_internal_callers(self):
        self.assertEqual(BudgetOverrunConfirmationForbidden.code, "budget_overrun_confirmation_forbidden")


class AccountKindBudgetGuardTests(TestCase):
    """بند ١٦٨ — تغيير نوع حساب عليه سطر موازنة مرفوض."""

    def setUp(self):
        self.company, self.branch, _roles = make_company_with_roles()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")

    def test_kind_change_blocked_when_budget_line_exists(self):
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )
        self.expense.kind = ChartOfAccount.Kind.ASSET

        with self.assertRaises(ValidationError):
            self.expense.save()

    def test_code_change_blocked_when_budget_line_exists(self):
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )
        self.expense.code = "6099"

        with self.assertRaises(ValidationError):
            self.expense.save()

    def test_kind_change_allowed_without_entries_or_budget(self):
        account = ChartOfAccount.objects.create(
            company=self.company, code="6999", name_ar="حساب بلا حركة", kind=ChartOfAccount.Kind.EXPENSE
        )
        account.kind = ChartOfAccount.Kind.ASSET
        account.save()
        account.refresh_from_db()
        self.assertEqual(account.kind, ChartOfAccount.Kind.ASSET)
