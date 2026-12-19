"""فحص الصحة وتمييز «الترخيص» من «العطل» (بند ١٩ ديسمبر ٢٠٢٦).

المطلوب الذي تحرسه هذه التستات: ردّ واحد لا يقول أي السببين كان يترك العميل
يظن أن ترخيصه انتهى وهو عطل — أو يجدد ترخيصًا سليمًا لأن الخادم متعب. الآن:

  * ترخيص منتهٍ/ناقص/غير صالح ⇒ 200 والحالة `degraded` والكود `license_read_only`
    (البرنامج يخدم قراءة فقط — بيانات العميل لا تُحبس).
  * عطل أثناء فحص الترخيص ⇒ 503 والكود `license_check_unavailable`.
  * قاعدة البيانات لا تُجيب ⇒ 503 والكود `database_unavailable`.
"""

import json
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from core import health, license_gate

EXPIRED = {"ok": False, "read_only": True, "reason": "expired", "message": "انتهى الترخيص"}
VALID = {"ok": True, "read_only": False, "reason": "ok", "message": "الترخيص ساري"}


class HealthPayloadTests(SimpleTestCase):
    def _payload(self, *, status=VALID, skip="", db_ok=True, raises=False):
        with (
            mock.patch.object(license_gate, "skip_reason", return_value=skip),
            mock.patch.object(license_gate, "license_status", return_value=status),
            mock.patch.object(health, "database_ok", return_value=db_ok),
        ):
            if raises:
                with mock.patch.object(license_gate, "license_status", side_effect=RuntimeError("boom")):
                    return health.health_payload()
            return health.health_payload()

    def test_valid_license_and_database_is_ok(self):
        payload = self._payload()
        self.assertEqual(payload["status"], health.STATUS_OK)
        self.assertEqual(payload["code"], health.CODE_OK)
        self.assertEqual(payload["database"], "ok")

    def test_expired_license_is_degraded_not_a_503(self):
        """ترخيص منتهٍ ليس عطلًا: الخادم يخدم، والقراءة مفتوحة."""
        payload = self._payload(status=EXPIRED)
        self.assertEqual(payload["status"], health.STATUS_DEGRADED)
        self.assertEqual(payload["code"], health.CODE_LICENSE_READ_ONLY)
        self.assertIn("ليس عطلًا", payload["detail"])
        self.assertEqual(payload["license"]["reason"], "expired")

    def test_license_check_fault_is_unavailable_and_named(self):
        payload = self._payload(raises=True)
        self.assertEqual(payload["status"], health.STATUS_UNAVAILABLE)
        self.assertEqual(payload["code"], health.CODE_LICENSE_CHECK_UNAVAILABLE)
        self.assertIn("عطل", payload["detail"])
        self.assertNotIn("انتهى الترخيص", payload["detail"])

    def test_database_fault_is_unavailable_and_named(self):
        payload = self._payload(db_ok=False)
        self.assertEqual(payload["status"], health.STATUS_UNAVAILABLE)
        self.assertEqual(payload["code"], health.CODE_DATABASE_UNAVAILABLE)
        self.assertIn("قاعدة البيانات", payload["detail"])

    def test_database_fault_wins_over_license_state(self):
        """عطلان معًا: الأول المذكور يجب أن يكون ما يمنع الخدمة فعلًا."""
        payload = self._payload(status=EXPIRED, db_ok=False)
        self.assertEqual(payload["code"], health.CODE_DATABASE_UNAVAILABLE)

    def test_switched_off_enforcement_is_not_a_fault(self):
        payload = self._payload(skip="disabled")
        self.assertEqual(payload["status"], health.STATUS_OK)
        self.assertFalse(payload["license"]["enforced"])

    def test_payload_never_carries_a_file_path(self):
        """رسالة الطبقة الداخلية تحمل مسار الملف؛ الفحص لا يعيدها."""
        leaky = {
            "ok": False,
            "read_only": True,
            "reason": "unreadable",
            "message": "تعذّر قراءة ملف الترخيص: /app/client-license/license.json",
        }
        payload = self._payload(status=leaky)
        self.assertNotIn("/app/client-license", str(payload))
        self.assertEqual(payload["code"], health.CODE_LICENSE_CHECK_UNAVAILABLE)


class ReasonCodeTests(SimpleTestCase):
    def test_license_states_map_to_read_only(self):
        for reason in ("expired", "missing", "invalid", "signature", "machine", "clock"):
            self.assertEqual(
                license_gate.reason_code({"ok": False, "reason": reason}),
                "license_read_only",
                reason,
            )

    def test_fault_states_map_to_check_unavailable(self):
        for reason in ("error", "unreadable"):
            self.assertEqual(
                license_gate.reason_code({"ok": False, "reason": reason}),
                "license_check_unavailable",
                reason,
            )

    def test_valid_license_maps_to_ok(self):
        self.assertEqual(license_gate.reason_code({"ok": True, "reason": "ok"}), "ok")


class WriteRefusalTests(SimpleTestCase):
    """رفض الكتابة يبقى 403 (لا يُحبس العميل عن بياناته) لكن الكود يفرّق."""

    def _response(self, reason, message):
        request = RequestFactory().post("/api/core/sales/")
        status = {"ok": False, "read_only": True, "reason": reason, "message": message}
        return license_gate.read_only_response(request, status)

    def test_fault_refusal_is_not_labelled_a_license_problem(self):
        response = self._response("error", "تعذّر التحقق من الترخيص")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["code"], "license_check_unavailable")
        self.assertEqual(response["X-License-Code"], "license_check_unavailable")
        self.assertIn("عطل", json.loads(response.content)["detail"])

    def test_expired_refusal_stays_a_license_refusal(self):
        response = self._response("expired", "انتهى الترخيص")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["code"], "license_read_only")
        self.assertEqual(response["X-License-Code"], "license_read_only")
        self.assertIn("انتهى الترخيص", json.loads(response.content)["detail"])

    def test_browser_page_for_a_fault_says_fault_not_expiry(self):
        request = RequestFactory().post("/some/page/", HTTP_ACCEPT="text/html")
        status = {"ok": False, "read_only": True, "reason": "error", "message": "تعذّر التحقق"}
        page = license_gate.read_only_response(request, status).content.decode("utf-8")
        self.assertIn("عطل", page)
        self.assertNotIn("مسار", page)


class StatusPayloadTests(SimpleTestCase):
    def _payload(self, status):
        with mock.patch.object(license_gate, "license_status", return_value=status):
            return license_gate.status_payload(force=True)

    def test_fault_payload_gives_no_renewal_advice(self):
        payload = self._payload({"ok": False, "read_only": True, "reason": "error", "message": "x"})
        self.assertTrue(payload["fault"])
        self.assertEqual(payload["code"], "license_check_unavailable")
        self.assertEqual(payload["message"], license_gate.FAULT_MESSAGE)
        self.assertNotIn("مزوّد البرنامج", payload["message"])

    def test_expired_payload_keeps_renewal_advice(self):
        payload = self._payload(
            {"ok": False, "read_only": True, "reason": "expired", "message": "x", "expires": "2020-01-01"}
        )
        self.assertFalse(payload["fault"])
        self.assertEqual(payload["code"], "license_read_only")
        self.assertIn("مزوّد البرنامج", payload["message"])

    def test_valid_payload_is_ok(self):
        payload = self._payload({"ok": True, "read_only": False, "reason": "ok", "message": "x", "expires": ""})
        self.assertEqual(payload["code"], "ok")
        self.assertFalse(payload["fault"])


class HealthEndpointTests(SimpleTestCase):
    # مسار الفشل في /api/health/ بيسأل قاعدة البيانات (فحص الاتصال)، فالسماح
    # بها هنا مقصود — بدونه Django يرفض الاستعلام في SimpleTestCase.
    databases = {"default"}

    def test_healthy_endpoint_returns_200(self):
        with (
            mock.patch.object(license_gate, "skip_reason", return_value=""),
            mock.patch.object(license_gate, "license_status", return_value=VALID),
            mock.patch.object(health, "database_ok", return_value=True),
        ):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], "ok")
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_read_only_license_still_answers_200(self):
        with (
            mock.patch.object(license_gate, "skip_reason", return_value=""),
            mock.patch.object(license_gate, "license_status", return_value=EXPIRED),
            mock.patch.object(health, "database_ok", return_value=True),
        ):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["code"], "license_read_only")
        self.assertEqual(response["X-Health-Code"], "license_read_only")

    def test_fault_answers_503_with_its_own_code(self):
        with (
            mock.patch.object(license_gate, "skip_reason", return_value=""),
            mock.patch.object(license_gate, "license_status", side_effect=RuntimeError("boom")),
            mock.patch.object(health, "database_ok", return_value=True),
        ):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content)["code"], "license_check_unavailable")

    def test_post_is_rejected(self):
        response = self.client.post("/api/health/")
        self.assertEqual(response.status_code, 405)
