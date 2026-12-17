"""مراجعة 16 ديسمبر — القسم 6، البند 21 (93): تسجيل CSID كان يقرأ
`compliance` بـ`bool(...)` فالنص "false" يصبح True (طلب امتثال بدل إنتاج)،
وكان يقبل استبدال شهادة إنتاج قائمة بشهادة امتثال بلا فحص بيئة ولا تدقيق.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from integrations.services import get_settings
from integrations.tests import make_company

CSID_URL = "/api/integrations/settings/register-csid/"


def _private_key_pem() -> str:
    """مفتاح RSA حقيقي — تسجيل CSID يبني CSR فعليًا من المفتاح."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


class CsidComplianceFlagTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        settings_obj = get_settings(self.company)
        settings_obj.authority = "zatca"
        settings_obj.private_key = _private_key_pem()
        settings_obj.save()

    def _post(self, compliance, *, patched):
        patched.return_value = {"certificate": "CERT", "secret": "SECRET", "request_id": "REQ-1"}
        payload = {"otp": "123456"}
        if compliance is not None:
            payload["compliance"] = compliance
        return self.client.post(CSID_URL, payload, format="json")

    def test_string_false_registers_production_not_compliance(self):
        with mock.patch("integrations.clients.ZatcaClient.request_csid") as patched:
            resp = self._post("false", patched=patched)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(patched.call_args.kwargs.get("compliance"), False)
        settings_obj = get_settings(self.company)
        self.assertEqual(settings_obj.environment, settings_obj.Environment.PRODUCTION)

    def test_unknown_value_is_rejected(self):
        with mock.patch("integrations.clients.ZatcaClient.request_csid") as patched:
            resp = self._post("maybe", patched=patched)
        self.assertEqual(resp.status_code, 400, resp.content)
        patched.assert_not_called()

    def test_compliance_cannot_replace_a_production_certificate(self):
        settings_obj = get_settings(self.company)
        settings_obj.environment = settings_obj.Environment.PRODUCTION
        settings_obj.save()
        with mock.patch("integrations.clients.ZatcaClient.request_csid") as patched:
            resp = self._post("true", patched=patched)
        self.assertEqual(resp.status_code, 400, resp.content)
        patched.assert_not_called()

    def test_compliance_registration_marks_the_environment_as_sandbox(self):
        with mock.patch("integrations.clients.ZatcaClient.request_csid") as patched:
            resp = self._post(True, patched=patched)
        self.assertEqual(resp.status_code, 200, resp.content)
        settings_obj = get_settings(self.company)
        self.assertEqual(settings_obj.environment, settings_obj.Environment.SANDBOX)

    def test_successful_registration_is_audited(self):
        with mock.patch("integrations.clients.ZatcaClient.request_csid") as patched:
            resp = self._post(False, patched=patched)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(AuditLog.objects.filter(company=self.company, resource_type="integration_settings").exists())
