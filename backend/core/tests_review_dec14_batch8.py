"""مراجعة 14/12/2026 — الدفعة 8: صلاحيات (فرع شركة أخرى، شعار SVG).

11) صاحب branch:all كان يقبل فرعًا من شركة أخرى عند الإنشاء (fill_branch
    وdefault_branch_for_create يقارنان بالفرع النشط لا بالشركة).
13) رفع شعار الشركة كان يقبل الصيغة من الترويسة وحدها: ملف محتواه SVG
    بترويسة image/png يُقبل ويُعاد داخل ورقة الطباعة.
"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def _make_company(name):
    company = create_company_with_setup(name=name)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"admin-{company.pk}",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CrossCompanyBranchTests(TestCase):
    """البند 11: فرع من شركة أخرى يُرفض ولو كان المستخدم صاحب كل الفروع."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = _make_company("شركة أ")
        cls.other_company, cls.other_branch, _ = _make_company("شركة ب")
        cls.cash = get_account(cls.company, "1000")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_create_with_a_branch_from_another_company_is_rejected(self):
        resp = self.client.post(
            "/api/treasury/accounts/",
            {
                "name": "صندوق",
                "kind": "CASH",
                "account": self.cash.pk,
                "branch": self.other_branch.pk,
                "opening_balance": "0",
            },
            format="json",
        )
        self.assertIn(resp.status_code, (400, 403), resp.content)


class CompanyLogoContentTests(TestCase):
    """البند 13: الشعار يُفحص بمحتواه لا بترويسته، وSVG مرفوض."""

    PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
        b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = _make_company("شركة الشعار")
        cls.url = f"/api/core/companies/{cls.company.pk}/logo/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_svg_declared_as_png_is_rejected(self):
        upload = SimpleUploadedFile(
            "logo.png",
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            content_type="image/png",
        )
        resp = self.client.post(self.url, {"file": upload}, format="multipart")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_real_png_is_accepted(self):
        upload = SimpleUploadedFile("logo.png", self.PNG, content_type="image/png")
        resp = self.client.post(self.url, {"file": upload}, format="multipart")
        self.assertEqual(resp.status_code, 200, resp.content)
