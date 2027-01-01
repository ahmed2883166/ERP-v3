"""مراجعة 14/12/2026 — الدفعة الثانية: الصلاحيات والنسخ الاحتياطي.

كل اختبار هنا يخص بندًا من بنود المراجعة: يُثبت السلوك الصحيح بعد الإصلاح
(وكان يفشل قبل الإصلاح على نفس البند).
"""

import datetime
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from assets.models import Asset, AssetCategory
from assets.services import seed_asset_categories
from backup import services as backup_services
from core import mfa
from core.models import MfaDevice, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import assign_role, seed_default_roles


# ---------------------------------------------------------------------------
# أدوات مشتركة
# ---------------------------------------------------------------------------


def make_company(name=None):
    """شركة كاملة (دليل حسابات + موديولات + أدوار) ومدير لها."""
    company = create_company_with_setup(name=name or unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=f"admin-{company.pk}",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_role(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


def make_user(company, branch, username, role, branch_scope=None):
    user = User.objects.create_user(username=username, password="pass1234", company=company, branch=branch)
    assign_role(user, role, company, branch_scope)
    return user


def _detail(resp):
    """جسم رد للقراءة في رسالة الفشل — FileResponse لا يملك .content."""
    return getattr(resp, "content", b"")


def _session_row(user):
    """صف جلسة قاعدة بيانات يخص المستخدم (كما يكتبه django.contrib.auth)."""
    from django.contrib.sessions.backends.db import SessionStore

    store = SessionStore()
    data = store.encode(
        {
            "_auth_user_id": str(user.pk),
            "_auth_user_backend": "django.contrib.auth.backends.ModelBackend",
            "_auth_user_hash": "x",
        }
    )
    return Session.objects.create(
        session_key=store.session_key, session_data=data, expire_date=timezone.now() + datetime.timedelta(days=1)
    )


# ---------------------------------------------------------------------------
# 1) مدير شركة لا ينزّل قاعدة البيانات كاملة (بيانات كل الشركات)
# ---------------------------------------------------------------------------


class FullDatabaseDownloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()

    def test_company_admin_cannot_download_whole_database(self):
        client = APIClient()
        client.force_authenticate(self.admin)
        with patch.object(backup_services, "write_encrypted_backup", lambda p: Path(p).write_bytes(b"PGDMP")):
            resp = client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 403, _detail(resp))

    def test_superuser_can_download_whole_database(self):
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        client = APIClient()
        client.force_authenticate(self.admin)
        with patch.object(backup_services, "write_encrypted_backup", lambda p: Path(p).write_bytes(b"PGDMP")):
            resp = client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 200, _detail(resp))

    def test_company_admin_cannot_download_stored_full_backup(self):
        from backup.models import BackupRun
        from backup.services import backup_dir

        name = f"erp-v3-auto-backup-c{self.company.pk}-20261214_120000_000000-abcdef01.dump"
        path = backup_dir() / name
        path.write_bytes(b"PGDMP-stored")
        BackupRun.objects.create(company=self.company, filename=name, status=BackupRun.STATUS_OK)
        try:
            client = APIClient()
            client.force_authenticate(self.admin)
            resp = client.get(f"/api/backup/auto/{name}/")
            self.assertEqual(resp.status_code, 403, _detail(resp))
        finally:
            path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 2) حذف فرع عليه أصل — يُرفض ولا يمسح الأصل معه
# ---------------------------------------------------------------------------


class BranchDeleteGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        # فرع ثانٍ بلا أي إسناد دور: الحارس الأول (إسنادات الأدوار) لا يعترض،
        # فيبقى الحارس المطلوب هو وجود مستندات على الفرع.
        from core.models import Branch

        cls.branch = Branch.objects.create(company=cls.company, name="فرع الأصول")
        seed_asset_categories(cls.company)
        category = AssetCategory.objects.get(company=cls.company, code="equipment")
        cls.asset = Asset.objects.create(
            company=cls.company,
            branch=cls.branch,
            category=category,
            code="A-100",
            name_ar="معدة بقيمة 100 ألف",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("100000"),
            useful_life_months=60,
            asset_account=get_account(cls.company, "1000"),
            accumulated_depreciation_account=get_account(cls.company, "1010"),
            depreciation_expense_account=get_account(cls.company, "5000"),
            disposal_gain_account=get_account(cls.company, "4000"),
            disposal_loss_account=get_account(cls.company, "5100"),
        )

    def test_branch_with_asset_is_not_deleted(self):
        client = APIClient()
        client.force_authenticate(self.admin)
        resp = client.delete(f"/api/core/branches/{self.branch.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(Asset.objects.filter(pk=self.asset.pk).exists())
        self.assertTrue(self.company.branches.filter(pk=self.branch.pk).exists())


# ---------------------------------------------------------------------------
# 3) التصفير ينظّف المستخدمين والجلسات والرموز والمصادقة الثنائية
# ---------------------------------------------------------------------------


class WipeCleansAccountsTests(TestCase):
    def test_wipe_removes_users_sessions_tokens_and_mfa(self):
        company, branch, admin, roles = make_company()
        other = User.objects.create_user(username="other", password="pass1234", company=company, branch=branch)
        other_token = Token.objects.create(user=other)
        admin_token = Token.objects.create(user=admin)
        other_session = _session_row(other)
        MfaDevice.objects.create(user=other, secret=mfa.generate_secret(), confirmed_at=timezone.now())
        MfaDevice.objects.create(user=admin, secret=mfa.generate_secret(), confirmed_at=timezone.now())

        summary = backup_services.perform_wipe(company, actor=admin)

        self.assertFalse(User.objects.filter(pk=other.pk).exists(), "مستخدم الشركة الآخر يجب أن يُحذف بالتصفير")
        self.assertTrue(User.objects.filter(pk=admin.pk).exists(), "حساب من طلب التصفير يبقى")
        self.assertFalse(Token.objects.filter(pk__in=[other_token.pk, admin_token.pk]).exists())
        self.assertFalse(Session.objects.filter(session_key=other_session.session_key).exists())
        self.assertFalse(MfaDevice.objects.filter(user_id__in=[other.pk, admin.pk]).exists())
        self.assertEqual(summary["users_deleted"], 1)


# ---------------------------------------------------------------------------
# 4) المصادقة الثنائية: حد محاولات على التعطيل والاسترجاع، والتحديات القديمة تُبطل
# ---------------------------------------------------------------------------


class MfaAttemptLimitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        cls.user.set_password("pass1234")
        cls.user.save(update_fields=["password"])
        MfaDevice.objects.create(user=cls.user, secret=mfa.generate_secret(), confirmed_at=timezone.now())

    def _statuses(self, call, attempts=8):
        statuses = []
        for _ in range(attempts):
            try:
                call()
            except mfa.MfaError as exc:
                statuses.append(exc.status)
        return statuses

    def test_disable_locks_after_repeated_wrong_codes(self):
        statuses = self._statuses(lambda: mfa.disable_mfa(self.user, "pass1234", "000000"))
        self.assertIn(429, statuses)

    def test_recovery_regenerate_locks_after_repeated_wrong_codes(self):
        statuses = self._statuses(lambda: mfa.regenerate_recovery_codes(self.user, "pass1234", "000000"))
        self.assertIn(429, statuses)

    def test_new_challenge_invalidates_previous_challenge(self):
        first, first_raw = mfa.create_challenge(self.user)
        second, second_raw = mfa.create_challenge(self.user)
        with self.assertRaises(mfa.MfaError) as first_ctx:
            mfa.verify_challenge(first_raw, "000000")
        self.assertIn(first_ctx.exception.code, {"challenge_used", "challenge_invalid"})
        # التحدي الأحدث يبقى صالحًا (يفشل بالكود لا بالتحدي).
        with self.assertRaises(mfa.MfaError) as ctx:
            mfa.verify_challenge(second_raw, "000000")
        self.assertNotIn(ctx.exception.code, {"challenge_used", "challenge_invalid", "challenge_expired"})


# ---------------------------------------------------------------------------
# 5) رمز الدخول يُبطَل بعد تبادله بجلسة
# ---------------------------------------------------------------------------


class TokenExchangeTests(TestCase):
    def test_token_is_revoked_after_exchange(self):
        company, branch, user, roles = make_company()
        token = Token.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", HTTP_X_ERP_CLIENT="web")
        resp = client.post("/api/auth/session/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data.get("auth_mode"), "session")
        self.assertFalse(Token.objects.filter(pk=token.pk).exists(), "الرمز يجب أن يُحذف بعد التبادل")

        fresh = APIClient()
        fresh.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        self.assertEqual(fresh.get("/api/auth/me/").status_code, 401)


# ---------------------------------------------------------------------------
# 6) keep_n = 0 لا يمسح كل النسخ المجدولة
# ---------------------------------------------------------------------------


class KeepNZeroTests(TestCase):
    def test_schedule_rejects_zero_keep(self):
        company, branch, admin, roles = make_company()
        client = APIClient()
        client.force_authenticate(admin)
        resp = client.post(
            "/api/backup/schedules/",
            {"frequency": "daily", "time_of_day": "02:00", "keep_n": 0},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_prune_never_deletes_the_last_scheduled_backup(self):
        company, branch, admin, roles = make_company()
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(3):
                Path(
                    tmp, f"erp-v3-scheduled-backup-c{company.pk}-2026121{index}_020000_000000-abcdef01.dump"
                ).write_bytes(b"PGDMP")
            with override_settings(BACKUP_DIR=tmp):
                backup_services.prune_scheduled_backups(keep=0, company=company)
            remaining = sorted(Path(tmp).glob("*.dump"))
        self.assertEqual(len(remaining), 1, remaining)


# ---------------------------------------------------------------------------
# 7) مستخدم فرعي لا يحذف إسناد دور عام على الشركة كلها
# ---------------------------------------------------------------------------


class CompanyWideAssignmentTests(TestCase):
    def test_branch_user_cannot_delete_company_wide_assignment(self):
        company, branch, admin, roles = make_company()
        target_role = make_role(company, "reader", [("core", "view")])
        spare_role = make_role(company, "reader2", [("core", "view")])
        actor_role = make_role(
            company,
            "branch_perms",
            [("core", "view"), ("permissions", "view"), ("permissions", "delete")],
        )
        actor = make_user(company, branch, "branch-perms", actor_role, branch)
        target = User.objects.create_user(username="target", password="pass1234", company=company, branch=branch)
        assignment = assign_role(target, target_role, company, None)
        assign_role(target, spare_role, company, None)

        client = APIClient()
        client.force_authenticate(actor)
        resp = client.delete(f"/api/permissions/user-roles/{assignment.pk}/")
        self.assertEqual(resp.status_code, 403, getattr(resp, "data", resp.content))
        self.assertTrue(UserRole.objects.filter(pk=assignment.pk).exists())


# ---------------------------------------------------------------------------
# 8) مستخدم فرعي لا يعدّل إعدادات الشركة كلها
# ---------------------------------------------------------------------------


class CompanySettingsScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        role = make_role(
            cls.company,
            "branch_settings",
            [
                ("core", "view"),
                ("core", "manage"),
                ("approvals", "view"),
                ("approvals", "edit"),
                ("hr", "view"),
                ("hr", "create"),
                ("hr", "edit"),
                ("hr", "delete"),
            ],
        )
        cls.sub = make_user(cls.company, cls.branch, "branch-settings", role, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.sub)

    def test_company_name_cannot_be_changed(self):
        resp = self.client.patch(f"/api/core/companies/{self.company.pk}/", {"name": "اسم جديد"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.company.refresh_from_db()
        self.assertNotEqual(self.company.name, "اسم جديد")

    def test_discount_policy_cannot_be_changed(self):
        resp = self.client.put("/api/approvals/policy/", {"sales_max_discount_pct": "50"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_payroll_component_cannot_be_created(self):
        resp = self.client.post(
            "/api/hr/payroll-components/",
            {
                "code": "X1",
                "name_ar": "بدل",
                "kind": "earning",
                "method": "fixed",
                "default_value": "100",
                "expense_account": get_account(self.company, "5000").id,
                "payable_account": get_account(self.company, "2000").id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_leave_policy_cannot_be_changed(self):
        resp = self.client.put("/api/hr/leave-policy/", {"annual_days": "30"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


# ---------------------------------------------------------------------------
# 9) نسخ الوجهة الثانية تُقلَّم بنفس سياسة الاحتفاظ
# ---------------------------------------------------------------------------


class SecondaryPruneTests(TestCase):
    def test_download_copies_to_secondary_are_pruned(self):
        company, branch, admin, roles = make_company()
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as primary:
            settings_obj = backup_services.get_backup_settings(company)
            settings_obj.secondary_dir = str(Path(root) / "secondary")
            settings_obj.save(update_fields=["secondary_dir"])
            with override_settings(BACKUP_SECONDARY_ROOT=root):
                for index in range(3):
                    # ملف موسوم بشركته: التقليم يعمل على وسم الشركة وحدها.
                    name = backup_services.backup_filename_now(company=company)
                    path = Path(primary, name)
                    path.write_bytes(b"PGDMP-enc")
                    with patch.object(backup_services.crypto, "is_encrypted_file", return_value=True):
                        result = backup_services.copy_to_secondary(company, path, prefix="erp-v3-backup-", keep=2)
                    self.assertTrue(result["ok"], result)
            copied = sorted((Path(root) / "secondary").glob("*.dump"))
        self.assertEqual(len(copied), 2, copied)

    def test_untagged_secondary_copies_are_not_pruned(self):
        """ملف بلا وسم شركة قد يكون لشركة أخرى — التقليم لا يمسّه (دفعة 13)."""
        company, branch, admin, roles = make_company()
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as primary:
            settings_obj = backup_services.get_backup_settings(company)
            settings_obj.secondary_dir = str(Path(root) / "secondary")
            settings_obj.save(update_fields=["secondary_dir"])
            with override_settings(BACKUP_SECONDARY_ROOT=root):
                for index in range(3):
                    # كما في BackupDownloadView: اسم بلا معرّف شركة.
                    name = backup_services.backup_filename_now()
                    path = Path(primary, name)
                    path.write_bytes(b"PGDMP-enc")
                    with patch.object(backup_services.crypto, "is_encrypted_file", return_value=True):
                        result = backup_services.copy_to_secondary(company, path, prefix="erp-v3-backup-", keep=2)
                    self.assertTrue(result["ok"], result)
            copied = sorted((Path(root) / "secondary").glob("*.dump"))
        self.assertEqual(len(copied), 3, copied)


# ---------------------------------------------------------------------------
# 10) غياب FIELD_ENCRYPTION_KEY يوقف التشغيل في الإنتاج
# ---------------------------------------------------------------------------


class FieldEncryptionKeyStartupTests(TestCase):
    def test_production_refuses_to_start_without_key(self):
        from core.startup import assert_field_encryption_key

        with self.assertRaises(ImproperlyConfigured):
            assert_field_encryption_key("", debug=False, testing=False)

    def test_development_and_tests_keep_running(self):
        from core.startup import assert_field_encryption_key

        assert_field_encryption_key("", debug=True, testing=False)
        assert_field_encryption_key("", debug=False, testing=True)

    def test_key_present_passes(self):
        from core.startup import assert_field_encryption_key

        assert_field_encryption_key("x" * 44, debug=False, testing=False)


# ---------------------------------------------------------------------------
# 11) حقن الصيغ في تصدير Excel
# ---------------------------------------------------------------------------


class ExcelFormulaInjectionTests(TestCase):
    def test_import_export_workbook_neutralises_formulas(self):
        from import_export.services import build_workbook

        buffer = build_workbook(["الاسم"], [["=1+1"], ["+SUM(A1:A2)"], ["-2+3"], ["@cmd"]])
        sheet = load_workbook(buffer).active
        for row in sheet.iter_rows(min_row=2, max_row=5, max_col=1):
            cell = row[0]
            self.assertNotEqual(cell.data_type, "f", f"خلية صيغة: {cell.value!r}")

    def test_report_xlsx_neutralises_formulas(self):
        from reports.export_engine import Column, Document, Header, Section, render_xlsx

        document = Document(
            title="تقرير",
            sections=[Section(title="قسم", columns=[Column(key="name", label="الاسم")], rows=[{"name": "=1+1"}])],
        )
        header = Header(
            company_name="شركة",
            branch_name="فرع",
            currency="EGP",
            exported_by="مستخدم",
            exported_at=timezone.now(),
        )
        sheet = load_workbook(__import__("io").BytesIO(render_xlsx(document, header))).active
        formulas = [cell.coordinate for row in sheet.iter_rows() for cell in row if cell.data_type == "f"]
        self.assertEqual(formulas, [])
