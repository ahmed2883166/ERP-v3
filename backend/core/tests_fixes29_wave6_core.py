"""fixes29 wave6 — core: تجميد عملة الشركة وبلدها بعد أول قيد مرحّل، حارس
فرع المستخدم في بطاقة المستخدم، وفرع رئيسي واحد لكل شركة."""

import datetime

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from core.models import Branch, Currency, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from purchasing.tests import make_company

COMPANY_URL = "/api/core/companies/"
USERS_URL = "/api/core/users/"


def _branch_limited_manager(test, username, branch):
    """مدير فرع: كل صلاحيات core بلا core:branch_all."""
    role = Role.objects.create(company=test.company, code=f"core_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="core"):
        if permission.action == "branch_all":
            continue
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=test.company, branch=branch
    )
    assign_role(user, role, test.company, branch)
    return user


def _other_currency(company):
    other = Currency.objects.exclude(pk=company.currency_id).first()
    if other is None:
        other = Currency.objects.create(code="USD", name_ar="دولار", name_en="Dollar", symbol="$")
    return other


class CompanyBaseSettingsFreezeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _post_entry(self):
        JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JE-1",
            entry_date=datetime.date.today(),
            status=JournalEntry.Status.POSTED,
            description="قيد افتتاحي",
        )

    def test_currency_is_frozen_after_a_posted_entry(self):
        other = _other_currency(self.company)
        self._post_entry()
        resp = self.client.patch(f"{COMPANY_URL}{self.company.pk}/", {"currency": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("currency", resp.json())
        self.company.refresh_from_db()
        self.assertNotEqual(self.company.currency_id, other.pk)

    def test_currency_is_editable_while_no_posted_entry_exists(self):
        other = _other_currency(self.company)
        resp = self.client.patch(f"{COMPANY_URL}{self.company.pk}/", {"currency": other.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.currency_id, other.pk)


class UserBranchGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.limited = _branch_limited_manager(cls, "br_manager", cls.branch)
        cls.target = User.objects.create_user(
            username="staffer", password="x", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.target.refresh_from_db()

    def test_manager_cannot_move_own_branch(self):
        resp = self.client.patch(f"{USERS_URL}{self.limited.pk}/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.limited.refresh_from_db()
        self.assertEqual(self.limited.branch_id, self.branch.pk)

    def test_manager_cannot_move_another_user_out_of_his_branch(self):
        resp = self.client.patch(f"{USERS_URL}{self.target.pk}/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.target.refresh_from_db()
        self.assertEqual(self.target.branch_id, self.branch.pk)

    def test_manager_cannot_clear_a_user_branch(self):
        resp = self.client.patch(f"{USERS_URL}{self.target.pk}/", {"branch": None}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_manager_can_assign_his_own_branch(self):
        other = User.objects.create_user(
            username="no_branch", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=None
        )
        resp = self.client.patch(f"{USERS_URL}{other.pk}/", {"branch": self.branch.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        other.refresh_from_db()
        self.assertEqual(other.branch_id, self.branch.pk)

    def test_full_access_admin_can_move_a_user_to_another_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.patch(f"{USERS_URL}{self.target.pk}/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.target.refresh_from_db()
        self.assertEqual(self.target.branch_id, self.branch2.pk)


class SingleMainBranchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_second_main_branch_is_rejected_by_the_database(self):
        Branch.objects.filter(pk=self.branch.pk).update(is_main=True)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Branch.objects.create(company=self.company, name="رئيسي ثانٍ", is_main=True)


class FiscalYearPreviewCloseGuardTests(TestCase):
    """معاينة إقفال السنة ترجع أرقام الشركة كلها: تحتاج نفس حارس close."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import seed_default_chart
        from core.services import create_fiscal_year

        cls.company, cls.branch, cls.admin = make_company()
        seed_default_chart(cls.company)
        cls.fy = create_fiscal_year(cls.company, 2025)
        role = Role.objects.create(company=cls.company, code="acc_viewer", name_ar="محاسب فرع")
        for permission in Permission.objects.filter(module__code="accounting"):
            if permission.action == "branch_all":
                continue
            RolePermission.objects.create(role=role, permission=permission)
        cls.accountant = User.objects.create_user(
            username="acc_branch", password="x", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )
        assign_role(cls.accountant, role, cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.accountant.refresh_from_db()

    def test_branch_accountant_cannot_preview_the_close(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get(f"/api/core/fiscal-years/{self.fy.pk}/preview_close/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_company_admin_can_preview_the_close(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(f"/api/core/fiscal-years/{self.fy.pk}/preview_close/")
        self.assertEqual(resp.status_code, 200, resp.content)
