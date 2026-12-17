"""جلسة الويب: كوكي HttpOnly + CSRF، وبقاء الرمز للعملاء غير المتصفحين.

هذه الاختبارات تثبّت ثلاثة أشياء معًا:
1. الواجهة (X-ERP-Client: web) تدخل بجلسة كوكي HttpOnly بلا أي رمز يُقرأ
   من الصفحة، وكل طلب غير آمن يحتاج ترويسة X-CSRFToken.
2. الرمز لم يُمس: أي عميل آخر (POS/سكربت/تكامل) يستلم رمزًا ويعمل به كما
   كان، وWEB_SESSION_AUTH=false يعيد السلوك القديم حرفيًا.
3. مدة البقاء داخل النظام لم تُقصَّر: عمر الجلسة = عمر الرمز، وتغيير كلمة
   المرور يقطع الجلسات الأخرى ويُبقي جلسة الجهاز الذي غيّرها.
"""

from django.conf import settings
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import User

LOGIN = "/api/auth/login/"
LOGOUT = "/api/auth/logout/"
ME = "/api/auth/me/"
CSRF = "/api/auth/csrf/"
SESSION_EXCHANGE = "/api/auth/session/"
CHANGE_PASSWORD = "/api/auth/change-password/"
PERMISSIONS = "/api/permissions/me/"

WEB = {"HTTP_X_ERP_CLIENT": "web"}
OLD_PASSWORD = "pass1234"
NEW_PASSWORD = "Qz7-mango-train"


def login(client, username="web1", password=OLD_PASSWORD, web=True, csrf=None):
    extra = dict(WEB) if web else {}
    if csrf is not None:
        extra["HTTP_X_CSRFTOKEN"] = csrf
    return client.post(LOGIN, {"username": username, "password": password}, format="json", **extra)


def make_user(username="web1", password=OLD_PASSWORD, **extra):
    return User.objects.create_user(username=username, password=password, role=User.Role.ADMIN, **extra)


def csrf_value(client):
    """قيمة كوكي CSRF كما يقرأها JavaScript من document.cookie."""
    return client.cookies[settings.CSRF_COOKIE_NAME].value


class SessionSettingsTests(TestCase):
    def test_session_lifetime_is_not_shorter_than_the_token(self):
        self.assertTrue(settings.WEB_SESSION_AUTH)
        ttl_days = settings.AUTH_TOKEN_TTL_DAYS
        self.assertGreater(ttl_days, 0)
        self.assertEqual(settings.SESSION_COOKIE_AGE, ttl_days * 86400)

    def test_session_cookie_is_not_readable_by_scripts(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        # كوكي CSRF يجب أن يقرأه JavaScript ليرسله في الترويسة.
        self.assertFalse(settings.CSRF_COOKIE_HTTPONLY)


class WebLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def test_web_login_returns_no_token_and_sets_a_session_cookie(self):
        client = APIClient()
        res = login(client)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "session")
        self.assertNotIn("token", res.data)
        self.assertEqual(res.data["user"]["username"], "web1")
        cookie = res.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(int(cookie["max-age"]), settings.SESSION_COOKIE_AGE)

    def test_session_cookie_authenticates_without_any_token(self):
        client = APIClient()
        login(client)
        self.assertEqual(client.get(ME).status_code, 200)

    def test_logout_ends_the_session(self):
        client = APIClient()
        login(client)
        self.assertEqual(client.post(LOGOUT).status_code, 204)
        self.assertEqual(client.get(ME).status_code, 401)

    def test_web_logout_leaves_pos_tokens_alone(self):
        """خروج المدير من المتصفح لا يُخرج جهاز POS على الحساب نفسه."""
        token = login(APIClient(), web=False).data["token"]
        pos = APIClient()
        pos.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        web = APIClient()
        login(web)
        self.assertEqual(web.post(LOGOUT).status_code, 204)
        self.assertEqual(web.get(ME).status_code, 401)
        self.assertEqual(pos.get(ME).status_code, 200)

    def test_csrf_endpoint_hands_out_the_cookie(self):
        client = APIClient()
        res = client.get(CSRF)
        self.assertEqual(res.status_code, 200)
        self.assertIn(settings.CSRF_COOKIE_NAME, res.cookies)


class NonBrowserClientsKeepTheTokenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def test_login_without_the_web_header_returns_a_token(self):
        client = APIClient()
        res = login(client, web=False)
        self.assertEqual(res.status_code, 200)
        # عقد الـ API لم يتغير لمن لا يطلب جلسة: نفس المفتاحين بالضبط.
        self.assertEqual(set(res.data.keys()), {"token", "user"})
        self.assertTrue(res.data["token"])
        self.assertNotIn(settings.SESSION_COOKIE_NAME, res.cookies)

    def test_that_token_authenticates_as_before(self):
        token = login(APIClient(), web=False).data["token"]
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get(ME).status_code, 200)

    def test_logout_kills_the_token_as_before(self):
        client = APIClient()
        token = login(client, web=False).data["token"]
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.post(LOGOUT).status_code, 204)
        self.assertEqual(client.get(ME).status_code, 401)


class RollbackSwitchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    @override_settings(WEB_SESSION_AUTH=False)
    def test_switch_off_returns_the_old_token_behaviour_to_the_web_client(self):
        client = APIClient()
        res = login(client)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "token")
        self.assertTrue(res.data["token"])
        self.assertNotIn(settings.SESSION_COOKIE_NAME, res.cookies)
        # الرمز يعمل، وهو ما تتوقعه الواجهة القديمة.
        client.credentials(HTTP_AUTHORIZATION=f"Token {res.data['token']}")
        self.assertEqual(client.get(ME).status_code, 200)

    @override_settings(WEB_SESSION_AUTH=False)
    def test_switch_off_makes_the_session_exchange_a_no_op(self):
        token = login(APIClient(), web=False).data["token"]
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        res = client.post(SESSION_EXCHANGE, **WEB)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "token")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, res.cookies)


class CsrfTests(TestCase):
    """الطلب غير الآمن بلا شهادة CSRF يُرفض — وهذا يشمل الدخول نفسه."""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def test_login_without_the_csrf_cookie_is_refused(self):
        client = APIClient(enforce_csrf_checks=True)
        self.assertEqual(login(client).status_code, 403)

    def test_login_after_fetching_the_csrf_cookie_works(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get(CSRF)
        res = login(client, csrf=csrf_value(client))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "session")

    def test_session_request_without_the_csrf_header_is_refused(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get(CSRF)
        login(client, csrf=csrf_value(client))
        self.assertEqual(client.post(LOGOUT).status_code, 403)
        self.assertEqual(client.post(LOGOUT, HTTP_X_CSRFTOKEN=csrf_value(client)).status_code, 204)

    def test_token_clients_do_not_need_csrf(self):
        # السكربتات لا تملك كوكي CSRF ولا جلسة؛ الرمز في الترويسة كافٍ كما كان.
        token = login(APIClient(enforce_csrf_checks=True), web=False).data["token"]
        client = APIClient(enforce_csrf_checks=True)
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get(ME).status_code, 200)


class PasswordChangeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def _change(self, client, current=OLD_PASSWORD, new=NEW_PASSWORD):
        # الواجهة تعلن نفسها في كل طلب، فتردّ بجلسة لا برمز.
        return client.post(
            CHANGE_PASSWORD,
            {"current_password": current, "new_password": new, "confirm_password": new},
            format="json",
            **WEB,
        )

    def test_current_session_survives_and_other_sessions_are_cut(self):
        here, elsewhere = APIClient(), APIClient()
        login(here)
        login(elsewhere)
        self.assertEqual(here.get(ME).status_code, 200)
        res = self._change(here)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "session")
        self.assertNotIn("token", res.data)
        # الجهاز الذي غيّر كلمة المرور يبقى داخل النظام.
        self.assertEqual(here.get(ME).status_code, 200)
        # أي جهاز آخر يسقط في أول طلب (مقابل إبطال الرمز القديم).
        self.assertEqual(elsewhere.get(ME).status_code, 401)

    def test_old_token_is_revoked_too(self):
        token = login(APIClient(), web=False).data["token"]
        other = APIClient()
        other.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        here = APIClient()
        login(here)
        self.assertEqual(self._change(here).status_code, 200)
        self.assertEqual(other.get(ME).status_code, 401)

    def test_web_client_without_a_session_still_gets_a_token(self):
        """حالة الحدّ: متصفح قديم ما زال على الرمز (لم يتم الترحيل) يغيّر
        كلمة مروره فلا يجب أن يُطرد — يستلم رمزًا جديدًا كما كان."""
        client = APIClient()
        token = login(APIClient(), web=False).data["token"]
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        res = client.post(
            CHANGE_PASSWORD,
            {"current_password": OLD_PASSWORD, "new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD},
            format="json",
            **WEB,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "token")
        self.assertIn("token", res.data)
        client.credentials(HTTP_AUTHORIZATION=f"Token {res.data['token']}")
        self.assertEqual(client.get(ME).status_code, 200)


class SessionExchangeTests(TestCase):
    """ترحيل من له رمز في المتصفح: جلسة تُفتح، والرمز يُمسح بعد إثباتها."""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def test_token_is_exchanged_for_a_working_session(self):
        token = login(APIClient(), web=False).data["token"]
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        res = client.post(SESSION_EXCHANGE, **WEB)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "session")
        self.assertNotIn("token", res.data)
        self.assertIn(settings.SESSION_COOKIE_NAME, res.cookies)
        # الكوكي وحده (بلا ترويسة رمز) يكفي بعد التبديل.
        client.credentials()
        self.assertEqual(client.get(ME).status_code, 200)


class MustChangePasswordOverSessionTests(TestCase):
    def test_flagged_user_is_blocked_until_the_password_changes(self):
        make_user(username="temp1", must_change_password=True)
        client = APIClient()
        login(client, username="temp1")
        blocked = client.get(PERMISSIONS)
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.data["detail"].code, "password_change_required")
        # /auth/me/ و/auth/change-password/ مسموحان دائمًا.
        self.assertEqual(client.get(ME).status_code, 200)
        res = client.post(
            CHANGE_PASSWORD,
            {"current_password": OLD_PASSWORD, "new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD},
            format="json",
            **WEB,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["auth_mode"], "session")
        after = client.get(ME)
        self.assertEqual(after.status_code, 200)
        self.assertFalse(after.data["must_change_password"])
