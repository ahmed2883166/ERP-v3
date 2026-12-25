"""اختبارات معالج الإعداد: شركة + أدوار + مدير + موديولات + دليل حسابات."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import DEFAULT_CHART
from core.models import Company, FiscalYear
from core.testing import unique_company_name
from modules.models import CompanyModule, Module
from permissions.models import Role, UserRole


class SetupFlowTests(TestCase):
    def test_setup_creates_everything(self):
        client = APIClient()
        # اسم فريد: قيد وحدة الاسم يمنع تكرار اسم شركة في نفس القاعدة.
        company_name = unique_company_name()
        resp = client.post(
            "/api/setup/",
            {
                "company": {
                    "name": company_name,
                    "currency_code": "EGP",
                    "tax_number": "123",
                    "phone": "01000000000",
                },
                "admin": {"username": "admin", "password": "Pass-1234-x", "first_name": "أحمد"},
                "activities": ["retail", "restaurant"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get(name=company_name)

        # توكن + شركة + مستخدم في الرد
        self.assertIn("token", resp.data)
        self.assertEqual(resp.data["user"]["username"], "admin")

        # سنة مالية + 12 فترة
        fy = FiscalYear.objects.get(company=company)
        self.assertEqual(fy.periods.count(), 12)

        # دليل الحسابات الافتراضي (49 حسابًا — 17 + 6 حسابات مرتبات من المرحلة 3
        # + 4 حسابات مقاولات من المرحلة 4: 1310/2300/4300/6300
        # + 5 حسابات أصول ثابتة من المرحلة 5: 1400/1410/6400/4210/6401
        # + 2 حسابا قطاع طبي من المرحلة 6: 1120/4310
        # + 2 حسابا العهد والاستحقاق: 1160/2120
        # + 1 حساب الأرباح المرحلة من قيود الإقفال: 3200
        # + 1 حساب احتياطي إعادة التقييم من مرحلة الطباعة/العناصر الصغيرة: 3210
        # + 4 حسابات الحزمة أ (المحاسبة): 1140/2130 خصم منبع، 4710/5710 فروق عملة
        # + 1 حساب الحزمة ب (التجارة والمخزون): 1210 بضاعة مسلّمة لم تُفوتر
        # + 3 حسابات وساطة النقل: 1170 عهد سائقين، 1180 دفعات/مطالبات أصحاب عربيات،
        #   2320 تأمين وادخار أصحاب العربيات المحتجَز
        # + 1 حساب تكلفة النقل المؤجلة: 1220
        # + 1 حساب الإيرادات المقدمة من العملاء: 2140
        # + 2 حسابا الاعتراف بالإيراد عند التسليم: 1230 ذمم غير مفوترة،
        #   4010 إيراد نقل غير مفوتر)
        # + 1 حساب شطب الأدوية المصروفة ثم أُلغيت فاتورتها: 5700
        # + 1 حساب فروقات جرد النقدية (عجز/زيادة): 5790
        # + 1 حساب مديونية تأمينات الشهر بلا أجر على الموظف: 1156
        # الفحص على المحتوى لا على رقم: الرقم الثابت كان يسقط مع كل حساب
        # جديد (1155، 2190، 5795).
        codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertEqual({code for code, _name, _kind in DEFAULT_CHART} - codes, set())
        # 1156 (مديونية تأمينات الشهر بلا أجر) ينشئه بذر HR وحده وليس في
        # DEFAULT_CHART — سطر الفرع يثبت وجوده بلا ما يفرض مساواة تامة هشّة.
        self.assertIn("1156", codes)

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

        # الأدوار الافتراضية العشرة (آخرها قوالب ٢٣/١٢: محاسب أول، كاشير،
        # أمين مخزن، موظف طبي) + إسناد المدير
        # 11 بعد دور موظف foreigntrade (permissions/0028، بند ٣٣) — الدور الجديد مسمّى هنا فلا يمرّ العدد وحده.
        self.assertEqual(Role.objects.filter(company=company).count(), 11)
        self.assertTrue(Role.objects.filter(company=company, code="foreigntrade_staff").exists())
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
            password="Pass-1234-x",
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
            password="Pass-1234-x",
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
                "admin": {"username": "admin2", "password": "Pass-1234-x"},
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

        User.objects.create_user(username="admin", password="Pass-1234-x", role=User.Role.ADMIN)
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            {"username": "admin", "password": "Pass-1234-x"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("token", resp.data)
        self.assertEqual(resp.data["user"]["username"], "admin")

    def test_change_password_rotates_token(self):
        from core.models import User

        User.objects.create_user(username="admin", password="Pass-1234-x", role=User.Role.ADMIN)
        client = APIClient()
        login = client.post(
            "/api/auth/login/",
            {"username": "admin", "password": "Pass-1234-x"},
            format="json",
        )
        old_token = login.data["token"]
        self.assertEqual(login.data["user"]["theme"], "light")
        client.credentials(HTTP_AUTHORIZATION=f"Token {old_token}")
        resp = client.post(
            "/api/auth/change-password/",
            {
                "current_password": "Pass-1234-x",
                "new_password": "newpass123",
                "confirm_password": "newpass123",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        new_token = resp.data["token"]
        self.assertNotEqual(new_token, old_token)
        # التوكن القديم مات، والجديد يعمل
        client.credentials(HTTP_AUTHORIZATION=f"Token {old_token}")
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)
        client.credentials(HTTP_AUTHORIZATION=f"Token {new_token}")
        self.assertEqual(client.get("/api/auth/me/").status_code, 200)
        # كلمة المرور القديمة لا تدخل، والجديدة تدخل
        anon = APIClient()
        self.assertEqual(
            anon.post(
                "/api/auth/login/",
                {"username": "admin", "password": "Pass-1234-x"},
                format="json",
            ).status_code,
            400,
        )
        self.assertEqual(
            anon.post(
                "/api/auth/login/",
                {"username": "admin", "password": "newpass123"},
                format="json",
            ).status_code,
            200,
        )

    def test_change_password_wrong_current_and_unauthenticated(self):
        from core.models import User

        user = User.objects.create_user(username="admin", password="Pass-1234-x", role=User.Role.ADMIN)
        anon = APIClient()
        resp = anon.post(
            "/api/auth/change-password/",
            {"current_password": "Pass-1234-x", "new_password": "newpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 401)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(
            "/api/auth/change-password/",
            {"current_password": "wrong-pass", "new_password": "newpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        user.refresh_from_db()
        self.assertTrue(user.check_password("Pass-1234-x"))

    def test_update_theme_persists_and_validates(self):
        from core.models import User

        user = User.objects.create_user(username="admin", password="Pass-1234-x", role=User.Role.ADMIN)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.patch("/api/auth/theme/", {"theme": "dark"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["theme"], "dark")
        user.refresh_from_db()
        self.assertEqual(user.theme, "dark")
        resp = client.patch("/api/auth/theme/", {"theme": "neon"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(APIClient().patch("/api/auth/theme/", {"theme": "dark"}, format="json").status_code, 401)

    def test_forgot_password_generic_and_reset_single_use(self):
        import re
        from datetime import timedelta

        from django.core import mail
        from django.test import override_settings
        from rest_framework.authtoken.models import Token

        from core.models import PasswordResetToken
        from retail.tests import make_company

        _, _, user = make_company()
        user.email = "admin@example.com"
        user.save(update_fields=["email"])
        old_token = Token.objects.create(user=user)
        client = APIClient()
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            unknown = client.post("/api/auth/forgot-password/", {"identifier": "nobody"}, format="json")
            known = client.post("/api/auth/forgot-password/", {"identifier": "admin"}, format="json")
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(unknown.data, known.data)
        self.assertEqual(len(mail.outbox), 1)
        match = re.search(r"token=([A-Za-z0-9_\-]+)", mail.outbox[0].body)
        self.assertIsNotNone(match)
        raw_token = match.group(1)
        stored = PasswordResetToken.objects.get(user=user)
        self.assertNotEqual(stored.token_hash, raw_token)
        self.assertLessEqual(stored.expires_at - stored.created_at, timedelta(hours=1, minutes=1))

        resp = client.post(
            "/api/auth/reset-password/",
            {"token": raw_token, "new_password": "resetpass123", "confirm_password": "resetpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        user.refresh_from_db()
        self.assertTrue(user.check_password("resetpass123"))
        self.assertFalse(Token.objects.filter(key=old_token.key).exists())
        # استخدام ثانٍ مرفوض
        resp = client.post(
            "/api/auth/reset-password/",
            {"token": raw_token, "new_password": "another123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_reset_password_expired_token_refused(self):
        import hashlib
        from datetime import timedelta

        from django.utils import timezone

        from core.models import PasswordResetToken, User

        user = User.objects.create_user(username="admin", password="Pass-1234-x", role=User.Role.ADMIN)
        PasswordResetToken.objects.create(
            user=user,
            token_hash=hashlib.sha256(b"expired-token").hexdigest(),
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        resp = APIClient().post(
            "/api/auth/reset-password/",
            {"token": "expired-token", "new_password": "resetpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        user.refresh_from_db()
        self.assertTrue(user.check_password("Pass-1234-x"))
