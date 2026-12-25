"""مراجعة 15/12/2026 — الدفعة 13 (استيراد/تصدير): معاينة بلا صلاحية
الكيان، وتصدير بلا أثر تدقيق، وإجراء «استيراد» غير معرَّف في سجل التدقيق.
"""

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from import_export.tests import make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role


def make_role(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


def xlsx_file(headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return SimpleUploadedFile(
        "test.xlsx",
        buf.read(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


class PreviewPermissionTests(TestCase):
    """D8أ: معاينة الاستيراد بصلاحية الكيان لا import_export:create وحدها."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company(modules=("retail",))
        role = make_role(self.company, "importer-only", [("import_export", "create")])
        self.user = User.objects.create_user(
            username="importer-only", password="x123456", company=self.company, branch=self.branch
        )
        assign_role(self.user, role, self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_preview_of_employees_without_hr_permission_is_refused(self):
        upload = xlsx_file(["code", "full_name_ar", "hire_date"], [["E1", "موظف", "2024-01-01"]])
        resp = self.client.post(
            "/api/import_export/preview/",
            {
                "entity": "employees",
                "file": upload,
                "mapping": '{"code": 1, "full_name_ar": 2, "hire_date": 3}',
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_preview_of_allowed_entity_still_works(self):
        role = make_role(
            self.company,
            "importer-products",
            [("import_export", "create"), ("retail", "view")],
        )
        user = User.objects.create_user(
            username="importer-products", password="x123456", company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, self.branch)
        self.client.force_authenticate(user=user)
        upload = xlsx_file(["name", "sku"], [["منتج", "SKU-1"]])
        resp = self.client.post(
            "/api/import_export/preview/",
            {"entity": "products", "file": upload, "mapping": '{"name": 1, "sku": 2}'},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class ExportAuditTests(TestCase):
    """D8ب: تصدير ملف كيان يُسجَّل في سجل التدقيق."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company(modules=("retail",))
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_export_writes_an_audit_row(self):
        before = AuditLog.objects.filter(action="export", resource_type="import_export").count()
        resp = self.client.get("/api/import_export/export/?entity=products")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = AuditLog.objects.filter(action="export", resource_type="import_export")
        self.assertEqual(rows.count(), before + 1)
        row = rows.order_by("-id").first()
        self.assertEqual(row.details.get("entity"), "products")
        self.assertEqual(row.company_id, self.company.pk)


class ImportActionChoiceTests(TestCase):
    """D8ج: action="import" مستخدم في الاستيراد ومعرَّف في السجل."""

    def test_import_action_is_a_defined_audit_action(self):
        self.assertIn("import", AuditLog.Action.values)
