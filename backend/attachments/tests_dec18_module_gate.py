"""وحدة معطّلة تغلق مرفقاتها: تعطيل المبيعات يخفي مرفقات فواتيرها.

مرفق فاتورة ليس «مرفقًا» فقط: منع شاشة المبيعات ثم قراءة مرفقاتها
من قائمة المرفقات يجعل التعطيل شكليًا. النطاق صار يشترط تفعيل
موديول المستند لا صلاحيته وحدها.
"""

import datetime
import tempfile
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from attachments.models import Attachment
from core.models import User
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening
from retail.models import SalesInvoice
from modules.services import activate_core_modules, activate_module, deactivate_module
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

TEST_MEDIA = tempfile.mkdtemp(prefix="erp-attach-module-")


def _custom_role(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class DisabledModuleAttachmentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة مرفقات الموديول", currency_code="EGP", country="EG")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_module(cls.company, "retail")
        seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="attach-hr-viewer", password="x", company=cls.company, branch=cls.branch
        )
        assign_role(
            cls.user,
            _custom_role(
                cls.company,
                "role-attach-hr",
                [("retail", "view"), ("attachments", "view"), ("attachments", "create")],
            ),
            cls.company,
            cls.branch,
        )
        today = datetime.date.today()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل مرفقات الموديول", opening_balance=Decimal("0")
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-MOD-1",
            invoice_date=today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        content = b"%PDF-1.4 fake"
        cls.attachment = Attachment.objects.create(
            company=cls.company,
            branch=cls.branch,
            content_type=ContentType.objects.get_for_model(cls.invoice),
            object_id=cls.invoice.pk,
            file=SimpleUploadedFile("فاتورة.pdf", content, content_type="application/pdf"),
            original_name="فاتورة.pdf",
            size=len(content),
        )
        cls.user.refresh_from_db()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _list_ids(self):
        resp = self.client.get("/api/attachments/files/")
        self.assertEqual(resp.status_code, 200, resp.content)
        payload = resp.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        return [row["id"] for row in rows]

    def test_active_module_attachment_is_visible(self):
        self.assertIn(self.attachment.pk, self._list_ids())

    def test_disabled_module_attachment_is_hidden(self):
        deactivate_module(self.company, "retail")
        self.assertNotIn(self.attachment.pk, self._list_ids())

    def test_disabled_module_attachment_cannot_be_downloaded(self):
        deactivate_module(self.company, "retail")
        resp = self.client.get(f"/api/attachments/files/{self.attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404, resp.content)
