"""بنود المراجعة العميقة (١٧ ديسمبر) — القسم ٦، البند ٣.

العيب: حد محاولات الدخول كان يُفحص بقراءة العدّاد فقط، ثم تُفحص كلمة المرور،
ثم يُسجَّل الفشل. طلبات متوازية على الحساب نفسه تمر كلها من الفحص قبل أن
يسجّل أيها فشله، فتُفحص كلمات مرور أكثر من الحد (١٢ في سيناريو التقرير
وحد المحاولات ٥).

الإصلاح: حجز المحاولة ذريًّا على عدّاد الحساب قبل فحص كلمة المرور؛ الزائد
عن الحد يُرفض فورًا ولو لم ينتهِ أي طلب آخر.
"""

import json
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from core import login_security
from core.models import CspReport, User
from permissions.services import UNSET_BRANCH, user_has_permission_in_request

LOGIN = "/api/auth/login/"


def _post(client, username, password, ip="10.0.0.1"):
    return client.post(LOGIN, {"username": username, "password": password}, format="json", REMOTE_ADDR=ip)


class LoginAttemptReservationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="victim", password="pass1234", role=User.Role.ADMIN)
        self.client = APIClient()

    def test_twelve_in_flight_attempts_only_five_pass_the_gate(self):
        # ١٢ طلبًا متوازيًا: كلها عند الفحص قبل أن يسجّل أيها فشله.
        granted = [i for i in range(12) if login_security.reserve_attempt("victim", "10.0.0.7") == 0]
        self.assertEqual(len(granted), 5, granted)
        self.assertEqual(len(set(granted)), 5)

    def test_endpoint_refuses_while_five_attempts_are_still_in_flight(self):
        for _ in range(5):
            self.assertEqual(login_security.reserve_attempt("victim", "10.0.0.8"), 0)
        # لا فشل مسجَّل بعد — كل الخمسة ما زالت تُفحص كلمات مرورها.
        response = _post(self.client, "victim", "wrong", ip="10.0.0.8")
        self.assertEqual(response.status_code, 429, response.content)
        self.assertIn("retry_after", response.data)

    def test_sequential_failures_still_lock_on_the_fifth(self):
        codes = [_post(self.client, "victim", "wrong", ip="10.0.0.9").status_code for _ in range(6)]
        self.assertEqual(codes[:5], [400] * 5, codes)
        self.assertEqual(codes[5], 429, codes)

    def test_successful_login_clears_the_reserved_count(self):
        self.assertEqual(_post(self.client, "victim", "pass1234").status_code, 200)
        self.assertEqual(_post(self.client, "victim", "pass1234").status_code, 200)


# ─── بند ٥: تقرير CSP العام بلا حد ولا تنظيف ──────────────────────────────
class CspReportBoundsTests(TestCase):
    def setUp(self):
        cache.clear()

    def _post(self, payload, ip="10.9.9.9"):
        return self.client.post(
            "/api/core/csp-report/",
            data=json.dumps(payload),
            content_type="application/json",
            REMOTE_ADDR=ip,
            HTTP_USER_AGENT="ua",
        )

    def test_report_list_is_capped(self):
        reports = [{"body": {"violated-directive": "script-src", "document-uri": "https://x/"}} for _ in range(50)]
        response = self._post(reports)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(CspReport.objects.count(), 20)

    def test_raw_payload_is_bounded(self):
        body = {f"k{i}": "v" * 100 for i in range(40)}
        body["long"] = "z" * 2000
        body["violated-directive"] = "script-src"
        response = self._post({"csp-report": body})
        self.assertEqual(response.status_code, 204)
        report = CspReport.objects.get()
        self.assertLessEqual(len(report.raw), 20)
        self.assertTrue(all(len(str(value)) <= 512 for value in report.raw.values()))

    def test_repeated_reports_from_one_ip_are_rate_limited(self):
        for _ in range(60):
            self._post({"csp-report": {"violated-directive": "script-src"}})
        stored = CspReport.objects.count()
        self.assertEqual(stored, 60)
        self._post({"csp-report": {"violated-directive": "script-src"}})
        self.assertEqual(CspReport.objects.count(), stored)


# ─── بند ٩: صلاحيات الطلب تُحسب كل فحص ────────────────────────────────────
class RequestPermissionCacheTests(TestCase):
    def test_permission_set_is_computed_once_per_request(self):
        user = User.objects.create_user(username="perm-cache", password="pass1234", role=User.Role.ADMIN)
        request = SimpleNamespace(user=user, headers={}, META={}, query_params={}, _permission_branch_scope=None)
        company = SimpleNamespace(pk=1)
        calls = []

        def fake_get_user_permissions(user, company, branch=UNSET_BRANCH):
            calls.append(branch)
            return {"core:view"}

        with mock.patch("permissions.services.get_user_permissions", side_effect=fake_get_user_permissions):
            self.assertTrue(user_has_permission_in_request(request, company, "core", "view"))
            self.assertFalse(user_has_permission_in_request(request, company, "core", "delete"))
            self.assertTrue(user_has_permission_in_request(request, company, "core", "view"))
        self.assertEqual(len(calls), 1, calls)
