"""اختبارات قوالب الطباعة: القوالب الثلاثة + إعداد الشركة لكل مستند."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

from printing.models import DOC_TYPES, TEMPLATES, PrintTemplateSetting
from printing.services import set_template, template_for


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PrintingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.qs = f"?company={cls.company.pk}"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_three_templates_exist(self):
        self.assertEqual(len(TEMPLATES), 3)
        self.assertEqual(set(TEMPLATES), {"classic", "modern", "compact"})
        # كل مستندات التشغيل المطبوعة صارت أنواعًا لها قوالب: 9 أصلية +
        # 14 مستندًا (عرض سعر، أمر بيع/شراء، إذن استلام، مردودان، سندان،
        # شيك، مستخلص مقاول، بوليصة نقل، تصفية صاحب عربية، قسيمة راتب،
        # قيد يومية).
        self.assertEqual(len(DOC_TYPES), 23)
        for key in ("sales_quotation", "goods_receipt", "waybill", "owner_settlement", "payslip"):
            self.assertIn(key, dict(DOC_TYPES))

    def test_default_template_is_classic(self):
        self.assertEqual(template_for(self.company, "sales_invoice"), "classic")

    def test_templates_endpoint_lists_three_and_settings(self):
        resp = self.client.get(f"/api/printing/print-templates/templates/{self.qs}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["templates"]), 3)
        self.assertEqual(len(resp.data["doc_types"]), 23)
        # كل الأنواع حاضرة بقالبها الافتراضي قبل أي حفظ.
        self.assertEqual(len(resp.data["settings"]), 23)
        self.assertEqual(resp.data["settings"]["sales_invoice"], "classic")

    def test_set_and_remember_template_per_doc_type(self):
        set_template(self.company, "sales_invoice", "modern")
        set_template(self.company, "trial_balance", "compact")
        self.assertEqual(template_for(self.company, "sales_invoice"), "modern")
        self.assertEqual(template_for(self.company, "trial_balance"), "compact")
        self.assertEqual(template_for(self.company, "general_ledger"), "classic")  # باقي الأنواع على الافتراضي

    def test_set_all_endpoint_saves_and_reports(self):
        resp = self.client.post(
            f"/api/printing/print-templates/set-all/{self.qs}",
            {"settings": {"sales_invoice": "modern", "trial_balance": "compact"}},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["settings"]["sales_invoice"], "modern")
        self.assertTrue(
            PrintTemplateSetting.objects.filter(
                company=self.company, doc_type="sales_invoice", template="modern"
            ).exists()
        )
        # جلبة القوالب تعكس الإعداد المحفوظ.
        resp = self.client.get(f"/api/printing/print-templates/templates/{self.qs}")
        self.assertEqual(resp.data["settings"]["sales_invoice"], "modern")
        self.assertEqual(resp.data["settings"]["trial_balance"], "compact")

    def test_settings_list_endpoint(self):
        set_template(self.company, "sales_invoice", "compact")
        resp = self.client.get(f"/api/printing/print-templates/{self.qs}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["template"], "compact")

    def test_invalid_template_rejected(self):
        resp = self.client.post(
            f"/api/printing/print-templates/set-all/{self.qs}", {"settings": {"sales_invoice": "fancy"}}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invalid_doc_type_rejected(self):
        resp = self.client.post(
            f"/api/printing/print-templates/set-all/{self.qs}", {"settings": {"unknown_doc": "classic"}}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
