"""عزل وصلاحيات — دفعة 17 ديسمبر 2026 (بندا التقرير ٦/٥ و٦/١٩).

٦/٥: كيانات على مستوى الشركة بلا فرع كان مستخدم فرعي يعدّلها بصلاحية
الموديول وحدها: التقويم الضريبي، قوالب الطباعة، شروط السداد، إعداد
الحضور، توكن جهاز البصمة، وإقرار الزكاة. القاعدة المطبَّقة: كتابة على كيان
بلا فرع تحتاج صلاحية كل الفروع (core:branch_all)، والقراءة تبقى كما هي،
وحارس كل إصلاح أضيق من الذي قبله لا أوسع.

٦/١٩: صلاحيات مزروعة لا يفحصها أي مسار — modules:*، integrations:*،
وdelete لخمسة موديولات لا حذف مباشر فيها. لا تُبذر، وحُذفت من القاعدة
بهجرة permissions.0019.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from integrations.models import DeviceToken, ZakatReturn
from integrations.services import issue_device_token
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    DEFAULT_ROLE_PERMISSIONS,
    PER_MODULE_ACTIONS,
    assign_role,
    seed_default_roles,
)

# صلاحيات مشرف فرع: كل ما تحتاجه شاشات هذه الكيانات، وبلا core:branch_all.
BRANCH_SUPERVISOR_PERMISSIONS = [
    ("core", "view"),
    ("alerts", "view"),
    ("alerts", "manage"),
    ("printing", "view"),
    ("printing", "manage"),
    ("partners", "view"),
    ("partners", "create"),
    ("partners", "edit"),
    ("partners", "delete"),
    ("hr", "view"),
    ("hr", "edit"),
    ("tax", "view"),
    ("tax", "manage"),
]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


def _setup_company(country="EG", currency="EGP"):
    company = create_company_with_setup(
        name=unique_company_name(), country=country, currency_code=currency, tax_number="123456789"
    )
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    return company, seed_default_roles(company)


class CompanyWideEntityWriteTests(TestCase):
    """كيان بلا فرع = كتابة تحتاج صلاحية كل الفروع."""

    @classmethod
    def setUpTestData(cls):
        cls.company, roles = _setup_company()
        cls.main_branch = cls.company.branches.filter(is_main=True).first()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.main_branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.main_branch)
        role = _make_role(cls.company, "branch_supervisor", "مشرف فرع", BRANCH_SUPERVISOR_PERMISSIONS)
        cls.branch_user = User.objects.create_user(
            username="branch-supervisor",
            password="x",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch2,
        )
        assign_role(cls.branch_user, role, cls.company, cls.branch2)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.admin.refresh_from_db()
        self.branch2.refresh_from_db()
        self.branch_user.refresh_from_db()
        self.main_branch.refresh_from_db()

    def _as(self, user):
        self.client.force_authenticate(user=user)
        return self.client

    def assert_needs_all_branches(self, resp):
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))

    # ── التقويم الضريبي (alerts) ─────────────────────────────────────
    def test_branch_supervisor_cannot_save_tax_calendar(self):
        resp = self._as(self.branch_user).put(
            "/api/alerts/tax-settings/save/", {"frequency": "quarterly", "due_day": 20}, format="json"
        )
        self.assert_needs_all_branches(resp)
        self.assertFalse(hasattr(self.company, "tax_filing_setting"))

    def test_company_wide_admin_can_save_tax_calendar(self):
        resp = self._as(self.admin).put(
            "/api/alerts/tax-settings/save/", {"frequency": "quarterly", "due_day": 20}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.tax_filing_setting.due_day, 20)

    def test_branch_supervisor_cannot_create_tax_calendar_row(self):
        resp = self._as(self.branch_user).post(
            "/api/alerts/tax-settings/", {"frequency": "annual", "due_day": 30}, format="json"
        )
        self.assert_needs_all_branches(resp)

    # ── قوالب الطباعة (printing) ─────────────────────────────────────
    def test_branch_supervisor_cannot_create_print_template(self):
        resp = self._as(self.branch_user).post(
            "/api/printing/print-templates/", {"doc_type": "sales_invoice", "template": "modern"}, format="json"
        )
        self.assert_needs_all_branches(resp)
        self.assertFalse(self.company.print_template_settings.exists())

    def test_branch_supervisor_cannot_bulk_save_print_templates(self):
        resp = self._as(self.branch_user).post(
            "/api/printing/print-templates/set-all/", {"settings": {"sales_invoice": "modern"}}, format="json"
        )
        self.assert_needs_all_branches(resp)

    def test_company_wide_admin_can_create_print_template(self):
        resp = self._as(self.admin).post(
            "/api/printing/print-templates/", {"doc_type": "sales_invoice", "template": "modern"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    # ── شروط السداد (partners) ───────────────────────────────────────
    def test_branch_supervisor_cannot_create_payment_term(self):
        resp = self._as(self.branch_user).post(
            "/api/partners/payment-terms/", {"name": "٩٩ يوم", "days": 99}, format="json"
        )
        self.assert_needs_all_branches(resp)
        self.assertFalse(self.company.payment_terms.filter(days=99).exists())

    def test_company_wide_admin_can_create_payment_term(self):
        resp = self._as(self.admin).post("/api/partners/payment-terms/", {"name": "٩٩ يوم", "days": 99}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    # ── وردية الحضور (integrations) ──────────────────────────────────
    def test_branch_supervisor_cannot_change_attendance_settings(self):
        resp = self._as(self.branch_user).patch(
            "/api/integrations/attendance-settings/", {"grace_minutes": 10}, format="json"
        )
        self.assert_needs_all_branches(resp)
        # القراءة تبقى متاحة، والقيمة لم تتغيّر.
        resp = self._as(self.branch_user).get("/api/integrations/attendance-settings/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["grace_minutes"], 0)

    def test_company_wide_admin_can_change_attendance_settings(self):
        resp = self._as(self.admin).patch(
            "/api/integrations/attendance-settings/", {"grace_minutes": 10}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    # ── توكن جهاز البصمة (integrations) ──────────────────────────────
    def test_branch_supervisor_cannot_reach_another_branch_device(self):
        device, _raw = issue_device_token(self.company, label="جهاز الفرع الرئيسي", branch=self.main_branch)
        resp = self._as(self.branch_user).delete(f"/api/integrations/device-tokens/{device.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        device.refresh_from_db()
        self.assertTrue(device.active)

    def test_branch_supervisor_cannot_cancel_company_wide_device(self):
        device, _raw = issue_device_token(self.company, label="جهاز بلا فرع")
        resp = self._as(self.branch_user).delete(f"/api/integrations/device-tokens/{device.pk}/")
        self.assert_needs_all_branches(resp)
        device.refresh_from_db()
        self.assertTrue(device.active)

    def test_branch_supervisor_lists_only_own_branch_devices(self):
        own, _ = issue_device_token(self.company, label="جهاز فرعه", branch=self.branch2)
        other, _ = issue_device_token(self.company, label="جهاز فرع آخر", branch=self.main_branch)
        resp = self._as(self.branch_user).get("/api/integrations/device-tokens/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(own.pk, ids)
        self.assertNotIn(other.pk, ids)

    def test_branch_supervisor_creates_device_scoped_to_own_branch(self):
        resp = self._as(self.branch_user).post(
            "/api/integrations/device-tokens/", {"label": "جهاز جديد"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(DeviceToken.objects.get(pk=resp.data["id"]).branch_id, self.branch2.pk)

    def test_company_wide_admin_can_cancel_company_wide_device(self):
        device, _raw = issue_device_token(self.company, label="جهاز بلا فرع")
        resp = self._as(self.admin).delete(f"/api/integrations/device-tokens/{device.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        device.refresh_from_db()
        self.assertFalse(device.active)


class ZakatReturnCompanyWideTests(TestCase):
    """إقرار الزكاة بند خليجي للشركة كلها: إنشاؤه واعتماده وسداده ليس عمل فرع."""

    @classmethod
    def setUpTestData(cls):
        cls.company, roles = _setup_company(country="SA", currency="SAR")
        cls.main_branch = cls.company.branches.filter(is_main=True).first()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.main_branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.main_branch)
        role = _make_role(cls.company, "branch_supervisor", "مشرف فرع", BRANCH_SUPERVISOR_PERMISSIONS)
        cls.branch_user = User.objects.create_user(
            username="branch-supervisor",
            password="x",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch2,
        )
        assign_role(cls.branch_user, role, cls.company, cls.branch2)
        cls.payload = {"period_start": "2026-01-01", "period_end": "2026-12-31", "equity": "1000000"}

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.admin.refresh_from_db()
        self.branch_user.refresh_from_db()

    def test_branch_supervisor_cannot_create_zakat_return(self):
        self.client.force_authenticate(user=self.branch_user)
        resp = self.client.post("/api/integrations/zakat-returns/", self.payload, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(ZakatReturn.objects.filter(company=self.company).exists())

    def test_company_wide_admin_can_create_zakat_return(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post("/api/integrations/zakat-returns/", self.payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class SeededPermissionHygieneTests(TestCase):
    """٦/١٩: لا صلاحية مزروعة لا يفحصها أي مسار."""

    @classmethod
    def setUpTestData(cls):
        cls.company, _roles = _setup_company()

    def test_modules_view_stays_seeded_even_though_the_server_never_checks_it(self):
        # الخادم لا يفحص modules:* (شاشتها محمية بـcore:manage)، لكن بند
        # القائمة /modules يرجع بـmodule="modules" وحارس المسارات في الواجهة
        # يفحص `${module}:view` — فحذف الصف كان يقفل الشاشة على الجميع.
        # item 91 removed modules:manage from the seed: unused permission = latent privilege escalation
        actions = set(Permission.objects.filter(module__code="modules").values_list("action", flat=True))
        self.assertEqual(actions, {"view"})
        self.assertEqual(PER_MODULE_ACTIONS["modules"], ["view"])

    def test_integrations_seeds_view_only(self):
        # view تبقى: الواجهة تفحص `${module}:view` لبند القائمة (nav.ts و
        # App.tsx) وبند الربط يحمل module="integrations". manage لا يفحصها
        # أي مسار في الخادم ولا في الواجهة.
        actions = set(Permission.objects.filter(module__code="integrations").values_list("action", flat=True))
        self.assertEqual(actions, {"view"})
        self.assertEqual(PER_MODULE_ACTIONS["integrations"], ["view"])

    def test_modules_without_direct_delete_have_no_delete_permission(self):
        for module_code in ("accruals", "custody", "cheques", "petty_cash", "cash_commitments"):
            self.assertFalse(Permission.objects.filter(module__code=module_code, action="delete").exists(), module_code)

    def test_every_default_role_pair_is_a_seeded_permission(self):
        seeded = {(perm.module.code, perm.action) for perm in Permission.objects.select_related("module")}
        for role_code, pairs in DEFAULT_ROLE_PERMISSIONS.items():
            for pair in pairs:
                self.assertIn(pair, seeded, f"{role_code}: {pair[0]}:{pair[1]}")


class IntegrationScreensReachabilityTests(TestCase):
    """شاشات الربط الثلاث تبقى مفتوحة بعد تنظيف الصلاحيات (٦/١٩).

    العيب الذي كشفته المراجعة: حذف `integrations:view` كان يقفل الفاتورة
    الإلكترونية والزكاة والبصمة على الجميع — حتى السوبر أدمن — لأن بنود
    /integrations/* ترجع من /modules/my-menus/ بـmodule="integrations"،
    والواجهة تفحص `${module}:view` في nav.ts وApp.tsx. الخادم لا يفحص
    integrations:view أبدًا، لكن الواجهة تفعل.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, roles = _setup_company(country="SA", currency="SAR")
        cls.main_branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.main_branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.main_branch)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.admin.refresh_from_db()
        self.main_branch.refresh_from_db()

    def test_integration_menus_are_present_and_carry_the_integrations_module(self):
        from modules.services import get_company_menus

        menus = {m["path"]: m["module"] for m in get_company_menus(self.company)}
        for path in ("/integrations/e-invoice", "/integrations/zakat", "/integrations/fingerprint"):
            self.assertIn(path, menus)
            self.assertEqual(menus[path], "integrations")

    def test_company_admin_holds_the_permission_the_menu_gate_checks(self):
        from permissions.services import get_user_permissions

        self.assertIn("integrations:view", get_user_permissions(self.admin, self.company, self.main_branch))

    def test_the_modules_menu_item_also_needs_its_view_permission(self):
        from modules.services import get_company_menus
        from permissions.services import get_user_permissions

        menus = {m["path"]: m["module"] for m in get_company_menus(self.company)}
        self.assertEqual(menus.get("/modules"), "modules")
        self.assertIn("modules:view", get_user_permissions(self.admin, self.company, self.main_branch))

    def test_the_three_integration_screens_answer_200(self):
        self.client.force_authenticate(user=self.admin)
        for url in (
            "/api/integrations/einvoice-records/",
            "/api/integrations/zakat-returns/",
            "/api/integrations/punches/",
        ):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, (url, resp.content))
