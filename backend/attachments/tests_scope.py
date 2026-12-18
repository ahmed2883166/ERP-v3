"""اختبارات نطاق المرفقات — المرفق يرث نطاق مستنده: الشركة، الفرع، وموديول المستند.

الفجوة التي تغلقها هذه الاختبارات: المرفق كان مقيّدًا بالشركة وحدها، فمستخدم
فرع يقرأ وينزّل ويحذف مرفقات فواتير/عقود/ملفات موظفين في فرع آخر، ويُرفق
ملفًا على مستند فرع آخر، ويصل لمرفقات موديول لا يملك صلاحية عرضه (عقود
موظفين بصلاحية مرفقات فقط). كما كان المسلسل يعرض مسار التخزين الداخلي
`media/attachments/<شركة>/<نوع>/<معرّف>/<اسم الملف>` وهو مسار قابل للتخمين.
"""

import datetime
import json
import os
import tempfile
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from attachments.models import Attachment
from core.models import Branch, User
from core.services import create_company_with_setup
from hr.models import Employee
from logistics.models import Waybill, WaybillExtraCharge
from partners.models import Customer, Supplier
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice

TEST_MEDIA = tempfile.mkdtemp(prefix="erp-attach-scope-")


def _new_company(name, username):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username,
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _custom_role(company, code, pairs):
    """دور مخصص بصلاحيات محددة — لاختبار ما لا يملكه المستخدم أيضًا."""
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class AttachmentScopeBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = _new_company("شركة المرفقات", "att-admin")
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.roles = seed_default_roles(cls.company)
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل المرفقات", opening_balance=Decimal("0")
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    # ─── تجهيز المستندات والمرفقات ──────────────────────────────────────
    def invoice(self, branch, number):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method="CREDIT",
        )

    def employee(self, branch, code):
        return Employee.objects.create(
            company=self.company,
            branch=branch,
            code=code,
            full_name_ar="موظف اختبار",
            hire_date=self.today,
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )

    def attachment(self, document, name="scan.pdf", content=b"%PDF-1.4 fake"):
        upload = SimpleUploadedFile(name, content, content_type="application/pdf")
        return Attachment.objects.create(
            company=self.company,
            branch=getattr(document, "branch", None),
            content_type=ContentType.objects.get_for_model(document),
            object_id=document.pk,
            file=upload,
            original_name=name,
            size=len(content),
        )

    def branch_user(self, username, branch, pairs):
        user = User.objects.create_user(
            username=username,
            password="<redacted>",
            company=self.company,
            branch=branch,
        )
        assign_role(user, _custom_role(self.company, f"role-{username}", pairs), self.company, branch)
        return user

    def upload(self, model, object_id, name="doc.pdf", content=b"%PDF-1.4 fake"):
        return self.client.post(
            "/api/attachments/files/",
            {"model": model, "object_id": object_id, "file": SimpleUploadedFile(name, content)},
            format="multipart",
        )


class AttachmentBranchIsolationTests(AttachmentScopeBase):
    def setUp(self):
        super().setUp()
        self.other_invoice = self.invoice(self.branch2, "INV-B2-1")
        self.other_attachment = self.attachment(self.other_invoice, name="فرع-تاني.pdf")
        self.branch_user1 = self.branch_user(
            "branch-one-user",
            self.branch,
            [
                ("retail", "view"),
                ("retail", "create"),
                ("attachments", "view"),
                ("attachments", "create"),
                ("attachments", "delete"),
            ],
        )
        self.client.force_authenticate(user=self.branch_user1)

    def test_list_hides_other_branch_attachment(self):
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = [row["id"] for row in resp.data["results"]]
        self.assertNotIn(self.other_attachment.pk, ids)

    def test_list_by_document_hides_other_branch_attachment(self):
        resp = self.client.get(
            f"/api/attachments/files/?model=retail.salesinvoice&object_id={self.other_invoice.pk}",
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["results"], [])

    def test_retrieve_other_branch_attachment_is_404(self):
        resp = self.client.get(f"/api/attachments/files/{self.other_attachment.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_download_other_branch_attachment_is_404(self):
        resp = self.client.get(f"/api/attachments/files/{self.other_attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404)

    def test_delete_other_branch_attachment_is_404(self):
        resp = self.client.delete(f"/api/attachments/files/{self.other_attachment.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertTrue(Attachment.objects.filter(pk=self.other_attachment.pk).exists())

    def test_upload_to_other_branch_document_is_404(self):
        before = Attachment.objects.count()
        resp = self.upload("retail.salesinvoice", self.other_invoice.pk)
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertEqual(Attachment.objects.count(), before)

    def test_own_branch_attachment_still_works(self):
        own_invoice = self.invoice(self.branch, "INV-B1-1")
        resp = self.upload("retail.salesinvoice", own_invoice.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        att_id = resp.data["id"]
        self.assertEqual(Attachment.objects.get(pk=att_id).branch_id, self.branch.pk)
        resp = self.client.get(f"/api/attachments/files/{att_id}/download/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-1.4 fake")

    def test_company_level_user_keeps_all_branches(self):
        # مدير الشركة (branch:all): الهيدر يضيّق عرضه فقط، ويعمل في كل الفروع.
        self.client.force_authenticate(user=self.admin)
        own_invoice = self.invoice(self.branch, "INV-B1-2")
        own_attachment = self.attachment(own_invoice, name="فرعي.pdf")
        resp = self.client.get("/api/attachments/files/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.other_attachment.pk, own_attachment.pk})
        for att in (self.other_attachment, own_attachment):
            resp = self.client.get(f"/api/attachments/files/{att.pk}/download/", HTTP_X_BRANCH="all")
            self.assertEqual(resp.status_code, 200)
        # بلا هيدر: النطاق الافتراضي فرعه هو.
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual({row["id"] for row in resp.data["results"]}, {own_attachment.pk})
        # ورفع على مستند فرع آخر مسموح لصاحب «كل الفروع».
        resp = self.upload("retail.salesinvoice", self.other_invoice.pk)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_all_user_with_branch_header_is_narrowed(self):
        # الهيدر يضيّق العرض لا الصلاحية: مدير يختار فرعًا يرى مرفقاته وحده.
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/attachments/files/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.other_attachment.pk})


class AttachmentModuleScopeTests(AttachmentScopeBase):
    def setUp(self):
        super().setUp()
        # مستند موارد بشرية في فرع المستخدم نفسه — النطاق هنا هو الصلاحية لا الفرع.
        self.employee = self.employee(self.branch, "EMP-1")
        self.contract = self.attachment(self.employee, name="عقد-موظف.pdf")
        self.attachments_only = self.branch_user(
            "attachments-only",
            self.branch,
            [("attachments", "view"), ("attachments", "create"), ("attachments", "delete")],
        )
        self.client.force_authenticate(user=self.attachments_only)

    def test_list_hides_documents_of_modules_user_cannot_view(self):
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = [row["id"] for row in resp.data["results"]]
        self.assertNotIn(self.contract.pk, ids)

    def test_download_employee_document_without_hr_view_refused(self):
        resp = self.client.get(f"/api/attachments/files/{self.contract.pk}/download/")
        self.assertIn(resp.status_code, (403, 404), resp.content)

    def test_upload_employee_document_without_hr_write_refused(self):
        resp = self.upload("hr.employee", self.employee.pk)
        self.assertIn(resp.status_code, (403, 404), resp.content)

    def test_hr_view_without_payroll_cannot_read_employee_document(self):
        # عقد الموظف والخطاب البنكي يحملان الأجر: hr:view وحدها لا تكفي.
        hr_user = self.branch_user(
            "hr-no-payroll",
            self.branch,
            [("hr", "view"), ("hr", "edit"), ("attachments", "view"), ("attachments", "create")],
        )
        self.client.force_authenticate(user=hr_user)
        resp = self.client.get(f"/api/attachments/files/{self.contract.pk}/download/")
        self.assertIn(resp.status_code, (403, 404), resp.content)
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(self.contract.pk, [row["id"] for row in resp.data["results"]])
        resp = self.upload("hr.employee", self.employee.pk, name="خطاب-بنكي.pdf")
        self.assertIn(resp.status_code, (403, 404), resp.content)

    def test_hr_user_reads_employee_document(self):
        hr_user = self.branch_user(
            "hr-user",
            self.branch,
            [
                ("hr", "view"),
                ("hr", "edit"),
                ("hr", "view_payroll"),
                ("attachments", "view"),
                ("attachments", "create"),
            ],
        )
        self.client.force_authenticate(user=hr_user)
        resp = self.client.get(f"/api/attachments/files/{self.contract.pk}/download/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-1.4 fake")
        resp = self.upload("hr.employee", self.employee.pk, name="ملحق-عقد.pdf")
        self.assertEqual(resp.status_code, 201, resp.content)


class AttachmentCompanyIsolationTests(AttachmentScopeBase):
    def test_other_company_attachment_is_invisible(self):
        other_company, other_branch, other_admin = _new_company("شركة ثانية للمرفقات", "other-admin")
        customer = create_customer_with_opening(company=other_company, name="عميل آخر", opening_balance=Decimal("0"))
        invoice = SalesInvoice.objects.create(
            company=other_company,
            branch=other_branch,
            customer=customer,
            number="INV-X-1",
            invoice_date=self.today,
            payment_method="CREDIT",
        )
        foreign = Attachment.objects.create(
            company=other_company,
            content_type=ContentType.objects.get_for_model(SalesInvoice),
            object_id=invoice.pk,
            file=SimpleUploadedFile("foreign.pdf", b"%PDF-1.4 fake"),
            original_name="foreign.pdf",
            size=13,
        )
        resp = self.client.get(f"/api/attachments/files/{foreign.pk}/download/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.get(f"/api/attachments/files/{foreign.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.upload("retail.salesinvoice", invoice.pk)
        self.assertEqual(resp.status_code, 404, resp.content)


class AttachmentPathExposureTests(AttachmentScopeBase):
    def test_payload_has_no_storage_path(self):
        invoice = self.invoice(self.branch, "INV-P-1")
        att = self.attachment(invoice)
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.data["results"] if r["id"] == att.pk)
        self.assertNotIn("file", row)
        self.assertIn(f"/api/attachments/files/{att.pk}/download/", row["download_url"])
        body = json.dumps(resp.data["results"], ensure_ascii=False)
        self.assertNotIn(f"attachments/{self.company.pk}/", body)
        self.assertNotIn(os.path.basename(att.file.name), body)

    def test_media_prefix_not_served_by_web_layer(self):
        # لا مسار /media/ يخدم الملفات: التنزيل عبر API وحده.
        invoice = self.invoice(self.branch, "INV-P-2")
        att = self.attachment(invoice)
        resp = self.client.get(f"/media/{att.file.name}")
        self.assertEqual(resp.status_code, 404)

    def test_stored_file_name_is_not_guessable(self):
        invoice = self.invoice(self.branch, "INV-P-3")
        att = self.attachment(invoice, name="فاتورة-يناير.pdf")
        stored = os.path.basename(att.file.name)
        self.assertNotIn("فاتورة", stored)
        self.assertNotEqual(stored, "فاتورة-يناير.pdf")
        self.assertTrue(stored.lower().endswith(".pdf"))
        # اسمان متطابقان لا يتصادمان في التخزين.
        second = self.attachment(self.invoice(self.branch, "INV-P-4"), name="فاتورة-يناير.pdf")
        self.assertNotEqual(att.file.name, second.file.name)


class WaybillExtraChargeAttachmentTests(AttachmentScopeBase):
    def setUp(self):
        super().setUp()
        activate_activity(self.company, "logistics")
        self.shipper = Customer.objects.create(company=self.company, name="شركة الشحن")
        self.owner = Supplier.objects.create(company=self.company, name="صاحب العربية")
        self.waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            owner=self.owner,
            origin="القاهرة",
            destination="الإسكندرية",
        )
        self.other_waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch2,
            shipper=self.shipper,
            owner=self.owner,
            origin="القاهرة",
            destination="أسوان",
        )
        self.charge = WaybillExtraCharge.objects.create(waybill=self.waybill, amount=Decimal("200"))
        self.other_charge = WaybillExtraCharge.objects.create(waybill=self.other_waybill, amount=Decimal("300"))
        self.logistics_user = self.branch_user(
            "logistics-branch-user",
            self.branch,
            [
                ("logistics", "view"),
                ("logistics", "create"),
                ("logistics", "edit"),
                ("attachments", "view"),
                ("attachments", "create"),
            ],
        )

    def test_unknown_document_is_404_not_500(self):
        # إضافة البوليصة ليس عليها حقل company؛ كانت تُسقط الطلب بخطأ 500.
        resp = self.upload("logistics.waybillextracharge", 999999)
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_own_branch_extra_charge_attachment(self):
        self.client.force_authenticate(user=self.logistics_user)
        resp = self.upload("logistics.waybillextracharge", self.charge.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Attachment.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_other_branch_extra_charge_attachment_refused(self):
        self.client.force_authenticate(user=self.logistics_user)
        resp = self.upload("logistics.waybillextracharge", self.other_charge.pk)
        self.assertEqual(resp.status_code, 404, resp.content)

    def _add_charge_with_receipt(self, waybill, name="إيصال.pdf", content=b"%PDF-1.4 fake"):
        return self.client.post(
            "/api/logistics/waybill-additions/",
            {
                "waybill": waybill.pk,
                "kind": "ROAD_SCALE",
                "description": "ميزان",
                "amount": "150",
                "bearer": "CLIENT",
                "reimburse_to": "OWNER_DRIVER",
                "receipt": SimpleUploadedFile(name, content),
            },
            format="multipart",
        )

    def test_receipt_upload_is_validated_and_path_hidden(self):
        self.client.force_authenticate(user=self.logistics_user)
        resp = self._add_charge_with_receipt(self.waybill)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertNotIn("receipt", resp.data)
        self.assertEqual(resp.data["receipt_name"], "إيصال.pdf")
        self.assertIn(f"/api/logistics/waybill-additions/{resp.data['id']}/receipt/", resp.data["receipt_download_url"])
        body = json.dumps(resp.data, ensure_ascii=False)
        self.assertNotIn("logistics/additions/", body)
        resp = self.client.get(f"/api/logistics/waybill-additions/{resp.data['id']}/receipt/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-1.4 fake")

    def test_receipt_rejects_unsafe_type(self):
        self.client.force_authenticate(user=self.logistics_user)
        resp = self._add_charge_with_receipt(self.waybill, name="run.exe", content=b"MZ")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_other_branch_receipt_not_reachable(self):
        self.client.force_authenticate(user=self.logistics_user)
        self.other_charge.receipt = SimpleUploadedFile("إيصال-فرع.pdf", b"%PDF-1.4 fake")
        self.other_charge.save()
        resp = self.client.get(f"/api/logistics/waybill-additions/{self.other_charge.pk}/receipt/")
        self.assertEqual(resp.status_code, 404)
