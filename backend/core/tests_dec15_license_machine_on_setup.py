"""إعداد الترخيص يرفض مفتاحًا صادرًا لجهاز آخر — لا بعد الإعداد."""

from __future__ import annotations

import base64
import datetime
import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from core import entitlements
from core import machine_id as machine_source
from core.entitlements import EntitlementError


def _sign(private, claims: dict) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    document = {
        "payload": payload,
        "signature": base64.b64encode(signature).decode("ascii"),
        "format": "admrail-license-v1",
    }
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )
    return json.dumps(document, ensure_ascii=False), public_pem


class LicenseMachineOnSetupTests(SimpleTestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import ec

        self.private = ec.generate_private_key(ec.SECP256R1())

    def _key(self, machine: str):
        claims = {
            "customer": "عميل",
            "edition": "client",
            "issued": datetime.date.today().isoformat(),
            "expires": (datetime.date.today() + datetime.timedelta(days=30)).isoformat(),
            "machine": machine,
            "activities": ["retail"],
        }
        return _sign(self.private, claims)

    def test_key_for_another_machine_is_refused_at_setup(self):
        text, public_pem = self._key("MACHINE-A")
        # معرّف الجهاز يأتي من النظام أولًا؛ الاختبار يضبطه صراحةً.
        with mock.patch.object(machine_source, "os_machine_id", return_value="MACHINE-B"):
            with override_settings(LICENSE_MACHINE_ID="MACHINE-B"):
                with self.assertRaisesMessage(EntitlementError, "صادر لجهاز آخر"):
                    entitlements.parse_key(text, public_key_pem=public_pem)

    def test_key_for_this_machine_is_accepted(self):
        text, public_pem = self._key("MACHINE-A")
        with mock.patch.object(machine_source, "os_machine_id", return_value="machine-a"):
            with override_settings(LICENSE_MACHINE_ID="machine-a"):
                license_obj = entitlements.parse_key(text, public_key_pem=public_pem)
        self.assertEqual(license_obj.machine, "MACHINE-A")

    def test_unbound_key_stays_valid_without_a_machine(self):
        text, public_pem = self._key("")
        with mock.patch.object(machine_source, "os_machine_id", return_value=""):
            with override_settings(LICENSE_MACHINE_ID=""):
                license_obj = entitlements.parse_key(text, public_key_pem=public_pem)
        self.assertEqual(license_obj.machine, "")
