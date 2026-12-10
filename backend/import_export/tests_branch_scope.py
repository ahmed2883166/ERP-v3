"""نطاق الفرع في استيراد وتصدير Excel (بند في مراجعة ERP-v3).

الثغرة: الاستيراد والتصدير كانا بلا أي نطاق فرع — مستخدم فرع يُنزل
ملفًا بموظفي كل الفروع ورواتبهم، واستيراد الموظفين كان يضعهم في
الفرع الرئيسي دائمًا ولو كان المستورد يعمل على فرع آخر.

المحمي هنا: التصدير يقرأ نطاق الفرع النشط، والمعاينة تُظهر الفرع الذي
ستُنشأ فيه الصفوف، واستيراد الموظفين ينشئ في فرع الطلب. صاحب «كل
الفروع» يعمل كما كان (يوجّه بالفرع النشط، وإلا فالفرع الرئيسي).
"""

import io
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from hr.models import Department, Employee, JobPosition
from hr.services import seed_company_hr_defaults
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles

EMPLOYEE_HEADERS = ["الكود", "الاسم", "الإدارة", "التعيين"]
EMPLOYEE_MAPPING = {"code": 0, "full_name_ar": 1, "department": 2, "hire_date": 3}


def xlsx_file(headers, rows, name="test.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(
        name, buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


def read_xlsx(content):
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    return [list(r) for r in ws.iter_rows(values_only=True)]


class ImportExportBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الاستيراد", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        seed_company_hr_defaults(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # موظف موارد بشرية مسند للفرع الثاني وحده: عنده hr:create و
        # import_export:create بلا صلاحية كل الفروع.
        self.branch_hr = self._user("hr2", self.other_branch, self.roles["hr"], User.Role.HR)
        self.client = APIClient()

        self.dept_main = Department.objects.create(
            company=self.company, code="D1", name_ar="إدارة الفرع الأول", branch=self.branch
        )
        self.dept_other = Department.objects.create(
            company=self.company, code="D2", name_ar="إدارة الفرع الثاني", branch=self.other_branch
        )
        self.employee_main = Employee.objects.create(
            company=self.company,
            code="MAIN-1",
            full_name_ar="موظف الفرع الأول",
            hire_date="2024-01-01",
            branch=self.branch,
            basic_salary="10000",
        )
        self.employee_other = Employee.objects.create(
            company=self.company,
            code="OTHER-1",
            full_name_ar="موظف الفرع الثاني",
            hire_date="2024-01-01",
            branch=self.other_branch,
            basic_salary="20000",
        )

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def _upload(self, user, path, rows, branch_header=None):
        self.client.force_authenticate(user=user)
        data = {
            "entity": "employees",
            "file": xlsx_file(EMPLOYEE_HEADERS, rows),
            "mapping": json.dumps(EMPLOYEE_MAPPING),
        }
        extra = {"HTTP_X_BRANCH": str(branch_header)} if branch_header is not None else {}
        return self.client.post(path, data, format="multipart", **extra)

    # ------------------------------------------------------------ التصدير
    def test_export_lists_only_the_requesting_branch(self):
        self.client.force_authenticate(user=self.branch_hr)
        resp = self.client.get("/api/import_export/export/?entity=employees")
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = [row[0] for row in read_xlsx(resp.content)[1:]]
        self.assertEqual(codes, ["OTHER-1"])

    def test_export_for_admin_covers_every_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/import_export/export/?entity=employees", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = sorted(row[0] for row in read_xlsx(resp.content)[1:])
        self.assertEqual(codes, ["MAIN-1", "OTHER-1"])

    def test_export_narrowed_by_header_for_admin(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/import_export/export/?entity=employees", HTTP_X_BRANCH=str(self.other_branch.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row[0] for row in read_xlsx(resp.content)[1:]], ["OTHER-1"])

    # ------------------------------------------------------------ الاستيراد
    def test_employee_import_creates_in_the_requesting_branch(self):
        """الثغرة: كان الاستيراد يضع الموظف في الفرع الرئيسي دائمًا."""
        resp = self._upload(
            self.branch_hr,
            "/api/import_export/import/",
            [["NEW-1", "موظف جديد", "إدارة الفرع الثاني", "2025-02-01"]],
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], 1, resp.data)
        employee = Employee.objects.get(company=self.company, code="NEW-1")
        self.assertEqual(employee.branch_id, self.other_branch.pk)
        self.assertEqual(employee.department_id, self.dept_other.pk)

    def test_employee_import_does_not_resolve_another_branch_department(self):
        resp = self._upload(
            self.branch_hr,
            "/api/import_export/import/",
            [["NEW-2", "موظف جديد", "إدارة الفرع الأول", "2025-02-01"]],
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], 0)
        self.assertEqual(resp.data["errors"][0]["field"], "department")
        self.assertFalse(Employee.objects.filter(company=self.company, code="NEW-2").exists())

    def test_preview_reports_the_target_branch_and_creates_nothing(self):
        resp = self._upload(
            self.branch_hr,
            "/api/import_export/preview/",
            [["NEW-3", "موظف جديد", "إدارة الفرع الثاني", "2025-02-01"]],
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch"], "فرع ثانٍ")
        self.assertEqual(resp.data["valid_rows"], 1)
        self.assertFalse(Employee.objects.filter(company=self.company, code="NEW-3").exists())

    def test_admin_import_without_branch_keeps_main_branch_default(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/import_export/import/",
            {
                "entity": "employees",
                "file": xlsx_file(EMPLOYEE_HEADERS, [["NEW-4", "موظف جديد", "إدارة الفرع الأول", "2025-02-01"]]),
                "mapping": json.dumps(EMPLOYEE_MAPPING),
            },
            format="multipart",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], 1, resp.data)
        employee = Employee.objects.get(company=self.company, code="NEW-4")
        self.assertEqual(employee.branch_id, self.branch.pk)

    def test_all_branches_preview_resolves_main_branch_before_validation(self):
        rows = [
            ["NEW-MAIN", "موظف جديد", self.dept_main.name_ar, "2025-02-01"],
            ["NEW-OTHER", "موظف جديد", self.dept_other.name_ar, "2025-02-01"],
        ]
        preview = self._upload(self.admin, "/api/import_export/preview/", rows, branch_header="all")
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(preview.data["branch"], self.branch.name)
        self.assertEqual(preview.data["valid_rows"], 1)
        self.assertEqual(preview.data["errors"][0]["field"], "department")
        run = self._upload(self.admin, "/api/import_export/import/", rows, branch_header="all")
        self.assertEqual(run.status_code, 200, run.content)
        self.assertEqual(run.data["created"], 1)
        self.assertEqual(run.data["errors"], preview.data["errors"])
        self.assertEqual(Employee.objects.get(code="NEW-MAIN").branch_id, self.branch.pk)
        self.assertFalse(Employee.objects.filter(code="NEW-OTHER").exists())

    def test_department_linked_positions_respect_employee_import_destination(self):
        position = JobPosition.objects.create(
            company=self.company, code="BRANCH-POS", name_ar="مسمى فرعي", department=self.dept_other
        )
        self.client.force_authenticate(user=self.admin)
        path = "/api/import_export/import/"
        headers = ["الكود", "الاسم", "التعيين", "المسمى"]
        rows = [["NEW-POS", "موظف جديد", "2025-02-01", position.name_ar]]
        mapping = {"code": 0, "full_name_ar": 1, "hire_date": 2, "position": 3}
        for branch, created in (("all", 0), (self.other_branch.pk, 1)):
            result = self.client.post(
                path,
                {"entity": "employees", "file": xlsx_file(headers, rows), "mapping": json.dumps(mapping)},
                format="multipart",
                HTTP_X_BRANCH=str(branch),
            )
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.data["created"], created)
        self.assertEqual(Employee.objects.get(code="NEW-POS").position, position)
