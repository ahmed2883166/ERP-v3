"""اختبارات معالج الإعداد: شركة + أدوار + مدير + موديولات + دليل حسابات."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from core.models import Company, FiscalYear
from modules.models import CompanyModule, Module
from permissions.models import Role, UserRole


class SetupFlowTests(TestCase):
    def test_setup_creates_everything(self):
        client = APIClient()
        resp = client.post(
            "/api/setup/",
            {
                "company": {
                    "name": "شركة الاختبار",
                    "currency_code": "EGP",
                    "tax_number": "123",
                    "phone": "01000000000",
                },
                "admin": {"username": "admin", "password": "pass1234", "first_name": "أحمد"},
                "activities": ["retail", "restaurant"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get(name="شركة الاختبار")

        # توكن + شركة + مستخدم في الرد
        self.assertIn("token", resp.data)
        self.assertEqual(resp.data["user"]["username"], "admin")

        # سنة مالية + 12 فترة
        fy = FiscalYear.objects.get(company=company)
        self.assertEqual(fy.periods.count(), 12)

        # دليل الحسابات الافتراضي (46 حسابًا — 17 + 6 حسابات مرتبات من المرحلة 3
        # + 4 حسابات مقاولات من المرحلة 4: 1310/2300/4300/6300
        # + 5 حسابات أصول ثابتة من المرحلة 5: 1400/1410/6400/4210/6401
        # + 2 حسابا قطاع طبي من المرحلة 6: 1120/4310
        # + 2 حسابا العهد والاستحقاق: 1160/2120
        # + 1 حساب الأرباح المرحلة من قيود الإقفال: 3200
        # + 1 حساب احتياطي إعادة التقييم من مرحلة الطباعة/العناصر الصغيرة: 3210
        # + 4 حسابات الحزمة أ (المحاسبة): 1140/2130 خصم منبع، 4710/5710 فروق عملة
        # + 1 حساب الحزمة ب (التجارة والمخزون): 1210 بضاعة مسلّمة لم تُفوتر
        # + 3 حسابات وساطة النقل: 1170 عهد سائقين، 1180 دفعات/مطالبات أصحاب عربيات،
        #   2320 تأمين وادخار أصحاب العربيات المحتجَز)
        self.assertEqual(ChartOfAccount.objects.filter(company=company).count(), 46)

        # موديولات النواة مفعّلة
        core_codes = set(Module.objects.filter(is_core=True).values_list("code", flat=True))
        active = set(
            CompanyModule.objects.filter(company=company, is_active=True).values_list("module__code", flat=True)
        )
        self.assertTrue(core_codes <= active, f"النواة غير مفعّلة بالكامل: {core_codes - active}")
        self.assertIn("permissions", active)
        self.assertIn("hr", active)  # الموارد البشرية من النواة (المرحلة 3)
        self.assertIn("custody", active)  # العهد من النواة
        self.assertIn("accruals", active)  # المستحق والمقدم من النواة

        # موديولات الأنشطة المختارة مفعّلة — بما فيها المطعم (المثال)
        self.assertIn("retail", active)
        self.assertIn("restaurant", active)
        self.assertNotIn("medical", active)

        # الأدوار الخمسة الافتراضية + إسناد المدير (أُضيف دور HR في المرحلة 3)
        self.assertEqual(Role.objects.filter(company=company).count(), 5)
        self.assertTrue(UserRole.objects.filter(company=company, user__username="admin", role__code="admin").exists())

    def test_setup_rejects_bad_input(self):
        client = APIClient()
        resp = client.post(
            "/api/setup/",
            {
                "company": {"name": ""},
                "admin": {"username": "a", "password": "123"},
                "activities": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_setup_with_existing_admin_after_reset(self):
        """مدير بلا شركة (بعد التصفير) ينشئ شركة جديدة بحسابه الحالي."""
        from core.models import User

        admin = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
        )
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            "/api/setup/",
            {
                "company": {"name": "شركة جديدة", "currency_code": "EGP"},
                "admin": {},
                "activities": ["retail"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["user"]["username"], "admin")
        self.assertIn("token", resp.data)
        admin.refresh_from_db()
        self.assertEqual(admin.company.name, "شركة جديدة")
        self.assertEqual(User.objects.count(), 1)  # بلا مستخدم جديد
        self.assertTrue(UserRole.objects.filter(company=admin.company, user=admin, role__code="admin").exists())

    def test_setup_with_existing_admin_refuses_when_has_company(self):
        from retail.tests import make_company

        _, _, admin = make_company()
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            "/api/setup/",
            {
                "company": {"name": "شركة ثانية", "currency_code": "EGP"},
                "admin": {},
                "activities": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_setup_with_existing_admin_refuses_non_admin(self):
        from core.models import User

        viewer = User.objects.create_user(
            username="viewer",
            password="pass1234",
            role=User.Role.VIEWER,
        )
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(
            "/api/setup/",
            {
                "company": {"name": "شركة جديدة", "currency_code": "EGP"},
                "admin": {},
                "activities": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_setup_refuses_second_company_with_new_admin(self):
        """إغلاق ثغرة الإعداد: لا شركة ثانية بمدير جديد متى وُجدت شركة."""
        from retail.tests import make_company

        make_company()
        client = APIClient()
        resp = client.post(
            "/api/setup/",
            {
                "company": {"name": "شركة ثانية", "currency_code": "EGP"},
                "admin": {"username": "admin2", "password": "pass1234"},
                "activities": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(Company.objects.count(), 1)


class LoginFlowTests(TestCase):
    def test_login_returns_token_and_user(self):
        """الواجهة تتوقع token + user؛ التوكن وحده يعيدها لصفحة الدخول."""
        from core.models import User

        User.objects.create_user(username="admin", password="pass1234", role=User.Role.ADMIN)
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            {"username": "admin", "password": "pass1234"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("token", resp.data)
        self.assertEqual(resp.data["user"]["username"], "admin")
