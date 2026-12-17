"""نطاق الفرع في جاهزية الربط: الفاتورة الإلكترونية والبصمة/الحضور.

المحمي هنا (بندان في مراجعة ERP-v3):
- الفاتورة الإلكترونية: السجل والتصدير والإرسال كانا بنطاق الشركة وحدها،
  فمحاسب فرع يعاين ويرسل فاتورة فرع آخر بمعرفة رقمها. الفرع الآن فرع
  فاتورة السجل نفسها: قائمة السجلات والطلبات، والمعاينة والإرسال.
- البصمة: المعاينة والتجميع كانا يمران على موظفي كل الفروع، فاستيراد
  فرع يعيد حساب حضور فرع آخر. المطابقة والتجميع والبصمات المحفوظة كلها
  داخل نطاق الفرع، والبصمة تُحفظ بفرع موظفها (أو بفرع الاستيراد).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from hr.models import AttendanceRecord, Employee
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, Stock

from .models import EInvoiceRecord, IntegrationSettings, RawPunch

RECORDS_URL = "/api/integrations/einvoice-records/"
SUBMISSIONS_URL = "/api/integrations/einvoice-submissions/"
PUNCHES_URL = "/api/integrations/punches/"


def _rows(response):
    data = response.data
    return data["results"] if isinstance(data, dict) and "results" in data else data


def _ids(response):
    return sorted(row["id"] for row in _rows(response))


class BranchScopeBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الفروع", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # محاسب مسند للفرع الثاني وحده: عنده tax:manage وhr:edit بلا
        # صلاحية كل الفروع — وهو مصدر الثغرة.
        self.branch_user = self._user("acc2", self.other_branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        # ما يحتاجه هذا الاختبار: إدارة الضرائب (الفاتورة الإلكترونية)
        # وتحرير الموارد البشرية (البصمة) داخل الفرع بلا صلاحية كل الفروع.
        self._grant(self.roles["accountant"], [("hr", "edit"), ("hr", "view"), ("tax", "view"), ("tax", "manage")])
        self.client = APIClient()

    def _grant(self, role, pairs):
        """منح صلاحيات إضافية للدور داخل الاختبار.

        أدوار الشركة الافتراضية تتغيّر (حُذف currency:manage وbudgets:manage
        من دور المحاسب في تشديد لاحق)، فالاختبار يمنح ما يحتاجه صراحةً
        بدل الاعتماد على محتوى الدور المزروع.
        """
        for module_code, action in pairs:
            permission = Permission.objects.get(module__code=module_code, action=action)
            RolePermission.objects.get_or_create(role=role, permission=permission)

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def as_user(self, user):
        self.client.force_authenticate(user=user)
        return self.client


class EInvoiceBranchScopeTests(BranchScopeBase):
    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        Stock.objects.create(
            company=self.company, branch=self.other_branch, product=self.product, quantity=Decimal("10")
        )
        self.today = str(datetime.date.today())
        self.invoice_1 = self._invoice(self.branch)
        self.invoice_2 = self._invoice(self.other_branch)
        # ربط مفعّل ببيانات اعتماد: الإرسال يصبح ممكنًا لصاحب الصلاحية.
        settings_obj = IntegrationSettings.objects.create(
            company=self.company,
            authority=IntegrationSettings.Authority.ETA,
            enabled=True,
            client_id="cid",
            client_secret="secret",
        )
        settings_obj.save()
        # السجل يُنشأ صراحةً: المعاينة صارت **قراءة فقط** (مراجعة 16 ديسمبر،
        # بند 4) — كانت تنشئ السجل بصلاحية قراءة. المعاينة نفسها تُستدعى
        # للتأكد من عملها، والسجل من مسار الإنشاء الرسمي.
        from integrations.services import ensure_record

        self._preview(self.invoice_1)
        self._preview(self.invoice_2)
        self.record_1 = ensure_record(SalesInvoice.objects.get(pk=self.invoice_1)).pk
        self.record_2 = ensure_record(SalesInvoice.objects.get(pk=self.invoice_2)).pk

    def _invoice(self, branch):
        self.as_user(self.admin)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "100", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        # الإرسال الإلكتروني للمعتمدة/المرحّلة فقط — الحالة تُضبط مباشرة
        # كما في بقية اختبارات الربط (لا مسار اعتماد/ترحيل مطلوب هنا).
        SalesInvoice.objects.filter(pk=invoice_id).update(status=SalesInvoice.Status.POSTED)
        return invoice_id

    def _preview(self, invoice_id):
        """معاينة كمدير: الفرع النشط (ترويسة X-Branch) يوجّه التشغيل."""
        self.as_user(self.admin)
        branch = SalesInvoice.objects.get(pk=invoice_id).branch
        resp = self.client.post(
            f"{RECORDS_URL}preview/", {"sales_invoice": invoice_id}, format="json", HTTP_X_BRANCH=str(branch.pk)
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    # ------------------------------------------------ قائمة السجلات
    def test_record_list_is_branch_scoped(self):
        self.as_user(self.branch_user)
        resp = self.client.get(RECORDS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.record_2])

    def test_admin_sees_records_of_every_branch_with_all_selected(self):
        self.as_user(self.admin)
        resp = self.client.get(RECORDS_URL, HTTP_X_BRANCH="all")
        self.assertEqual(_ids(resp), sorted([self.record_1, self.record_2]))

    def test_admin_default_scope_is_own_branch(self):
        self.as_user(self.admin)
        resp = self.client.get(RECORDS_URL)
        self.assertEqual(_ids(resp), [self.record_1])

    def test_admin_can_narrow_to_one_branch_by_header(self):
        self.as_user(self.admin)
        resp = self.client.get(RECORDS_URL, HTTP_X_BRANCH=str(self.other_branch.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.record_2])

    # ------------------------------------------------ المعاينة
    def test_preview_of_another_branch_invoice_is_404(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{RECORDS_URL}preview/", {"sales_invoice": self.invoice_1}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_preview_of_own_branch_invoice_passes(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{RECORDS_URL}preview/", {"sales_invoice": self.invoice_2}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["record"]["id"], self.record_2)

    # ------------------------------------------------ الإرسال
    def test_queue_of_another_branch_invoice_is_404_and_queues_nothing(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{RECORDS_URL}queue/", {"sales_invoice": self.invoice_1}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(EInvoiceRecord.objects.get(pk=self.record_1).submissions.exists())

    def test_queue_of_own_branch_invoice_passes(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{RECORDS_URL}queue/", {"sales_invoice": self.invoice_2}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(EInvoiceRecord.objects.get(pk=self.record_2).submissions.exists())

    # ------------------------------------------------ طلبات الإرسال
    def test_submission_list_and_process_are_branch_scoped(self):
        self.as_user(self.admin)
        foreign = self.client.post(
            f"{RECORDS_URL}queue/",
            {"sales_invoice": self.invoice_1},
            format="json",
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(foreign.status_code, 201, foreign.content)
        own = self.client.post(
            f"{RECORDS_URL}queue/",
            {"sales_invoice": self.invoice_2},
            format="json",
            HTTP_X_BRANCH=str(self.other_branch.pk),
        )
        self.assertEqual(own.status_code, 201, own.content)
        foreign_id, own_id = foreign.data["id"], own.data["id"]

        self.as_user(self.branch_user)
        resp = self.client.get(SUBMISSIONS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [own_id])
        # الطلب من فرع آخر: 404 كسجل غير موجود، ولا محاولة إرسال تُسجَّل.
        resp = self.client.post(f"{SUBMISSIONS_URL}{foreign_id}/process/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(EInvoiceRecord.objects.get(pk=self.record_1).submissions.get(pk=foreign_id).attempts)


class PunchBranchScopeTests(BranchScopeBase):
    def setUp(self):
        super().setUp()
        self.employee_1 = Employee.objects.create(
            company=self.company,
            code="E1",
            full_name_ar="موظف الفرع الأول",
            hire_date=datetime.date(2024, 1, 1),
            branch=self.branch,
            device_code="D1",
        )
        self.employee_2 = Employee.objects.create(
            company=self.company,
            code="E2",
            full_name_ar="موظف الفرع الثاني",
            hire_date=datetime.date(2024, 1, 1),
            branch=self.other_branch,
            device_code="D2",
        )
        self.punched_at = datetime.datetime(2026, 3, 2, 9, 0, tzinfo=datetime.timezone.utc)

    def _rows(self):
        return [
            {"device_code": "D1", "punched_at": "2026-03-02T09:00:00+00:00", "punch_type": "in"},
            {"device_code": "D2", "punched_at": "2026-03-02T09:05:00+00:00", "punch_type": "in"},
        ]

    def test_preview_matches_only_own_branch_employees(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{PUNCHES_URL}preview/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["matched"], 1)
        self.assertEqual(resp.data["unmatched_codes"], ["D1"])
        matched = [row for row in resp.data["rows"] if row["employee_id"]]
        self.assertEqual([row["employee_id"] for row in matched], [self.employee_2.pk])

    def test_admin_matches_every_branch_with_all_branches_selected(self):
        self.as_user(self.admin)
        resp = self.client.post(f"{PUNCHES_URL}preview/", {"rows": self._rows()}, format="json", HTTP_X_BRANCH="all")
        self.assertEqual(resp.data["matched"], 2)
        self.assertEqual(resp.data["unmatched_codes"], [])

    def test_admin_can_narrow_the_import_to_one_branch(self):
        self.as_user(self.admin)
        resp = self.client.post(
            f"{PUNCHES_URL}preview/", {"rows": self._rows()}, format="json", HTTP_X_BRANCH=str(self.branch.pk)
        )
        self.assertEqual(resp.data["matched"], 1)
        self.assertEqual(resp.data["unmatched_codes"], ["D2"])

    def test_commit_saves_punches_in_the_request_branch_only(self):
        self.as_user(self.branch_user)
        resp = self.client.post(f"{PUNCHES_URL}commit/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # بصمة الموظف في الفرع: محفوظة بفرعه ومطابَقة.
        own = RawPunch.objects.get(device_code="D2")
        self.assertEqual(own.employee_id, self.employee_2.pk)
        self.assertEqual(own.branch_id, self.other_branch.pk)
        # بصمة موظف الفرع الآخر: غير مطابَقة داخل هذا الفرع، فلا تمس موظفه.
        foreign = RawPunch.objects.get(device_code="D1")
        self.assertIsNone(foreign.employee_id)
        self.assertEqual(foreign.branch_id, self.other_branch.pk)

    def test_commit_does_not_touch_other_branch_attendance(self):
        RawPunch.objects.create(
            company=self.company,
            employee=self.employee_1,
            branch=self.branch,
            device_code="D1",
            punched_at=self.punched_at,
            punch_type=RawPunch.PunchType.IN,
        )
        self.as_user(self.branch_user)
        resp = self.client.post(f"{PUNCHES_URL}commit/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # حضور فرع آخر لم يُعاد حسابه من استيراد فرعنا.
        self.assertFalse(AttendanceRecord.objects.filter(employee=self.employee_1).exists())
        self.assertTrue(AttendanceRecord.objects.filter(employee=self.employee_2).exists())

    def test_punch_list_is_branch_scoped(self):
        RawPunch.objects.create(
            company=self.company,
            employee=self.employee_1,
            branch=self.branch,
            device_code="D1",
            punched_at=self.punched_at,
            punch_type=RawPunch.PunchType.IN,
        )
        RawPunch.objects.create(
            company=self.company,
            employee=self.employee_2,
            branch=self.other_branch,
            device_code="D2",
            punched_at=self.punched_at,
            punch_type=RawPunch.PunchType.IN,
        )
        self.as_user(self.branch_user)
        resp = self.client.get(PUNCHES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["device_code"] for row in _rows(resp)], ["D2"])

    def test_unmatched_codes_are_branch_scoped(self):
        RawPunch.objects.create(
            company=self.company,
            branch=self.branch,
            device_code="X1",
            punched_at=self.punched_at,
            punch_type=RawPunch.PunchType.IN,
        )
        RawPunch.objects.create(
            company=self.company,
            branch=self.other_branch,
            device_code="X2",
            punched_at=self.punched_at,
            punch_type=RawPunch.PunchType.IN,
        )
        self.as_user(self.branch_user)
        resp = self.client.get(f"{PUNCHES_URL}unmatched/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["unmatched_codes"], ["X2"])

    def test_unassigned_punches_are_visible_only_in_all_branches(self):
        punch = RawPunch.objects.create(company=self.company, device_code="LEGACY", punched_at=self.punched_at)
        self.as_user(self.branch_user)
        self.assertNotIn(punch.pk, _ids(self.client.get(PUNCHES_URL)))
        self.assertEqual(self.client.get(f"{PUNCHES_URL}{punch.pk}/").status_code, 404)
        self.as_user(self.admin)
        self.assertIn(punch.pk, _ids(self.client.get(PUNCHES_URL, HTTP_X_BRANCH="all")))

    def test_import_results_return_only_unmatched_codes_in_active_branch(self):
        for branch, code in ((self.branch, "OTHER"), (self.other_branch, "OWN"), (None, "LEGACY")):
            RawPunch.objects.create(company=self.company, branch=branch, device_code=code, punched_at=self.punched_at)
        self.as_user(self.branch_user)
        for action in ("commit", "device-push"):
            with self.subTest(action=action):
                resp = self.client.post(f"{PUNCHES_URL}{action}/", {"rows": []}, format="json")
                self.assertEqual(resp.status_code, 200, resp.content)
                self.assertEqual(resp.data["pairing"]["unmatched_codes"], ["OWN"])
