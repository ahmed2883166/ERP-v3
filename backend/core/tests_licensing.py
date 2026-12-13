"""اختبارات التحقق من الترخيص (core/licensing.py): التوقيع والانتهاء وارتباط الجهاز.

لا قاعدة بيانات ولا إعدادات: الوحدة نقية، والمفاتيح تُولَّد داخل الاختبار فلا
يعتمد أي اختبار على المفتاح العام الحقيقي في core/license_key.py.
"""

import base64
import json
from datetime import date, timedelta

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import SimpleTestCase

from core import licensing

TODAY = date(2026, 12, 13)


def _keypair():
    """مفتاح خاص ومفتاحه العام PEM — لكل اختبار مفتاحه."""
    private = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private, public_pem


def _claims(**overrides):
    claims = {
        "customer": "شركة النقل الثقيل",
        "edition": "client",
        "issued": "2026-12-13",
        "expires": "2027-12-13",
        "machine": "",
    }
    claims.update(overrides)
    return claims


def _document(private, claims, *, payload_override=None):
    """ملف ترخيص موقّع، مع إمكانية استبدال الـpayload بعد التوقيع (اختبار العبث)."""
    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = base64.b64encode(private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))).decode("ascii")
    if payload_override is not None:
        payload = payload_override
    return json.dumps({"payload": payload, "signature": signature}, ensure_ascii=False).encode("utf-8")


class ParseLicenseTests(SimpleTestCase):
    """التوقيع وحده: الترخيص السليم يُقرأ، وأي عبث يُرفض برسالة عربية."""

    def test_valid_license_parses_claims(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims())
        license_ = licensing.parse_license(raw, public_key_pem=public_pem)
        self.assertEqual(license_.customer, "شركة النقل الثقيل")
        self.assertEqual(license_.edition, "client")
        self.assertEqual(license_.expires, date(2027, 12, 13))
        self.assertIn("شركة النقل الثقيل", license_.summary_ar())

    def test_tampered_payload_is_rejected(self):
        private, public_pem = _keypair()
        tampered = json.dumps(_claims(expires="2037-12-13"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        raw = _document(private, _claims(), payload_override=tampered)
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.parse_license(raw, public_key_pem=public_pem)
        self.assertIn("توقيع", str(ctx.exception))

    def test_signature_from_another_key_is_rejected(self):
        other, _ = _keypair()
        _, public_pem = _keypair()
        raw = _document(other, _claims())
        with self.assertRaises(licensing.LicenseError):
            licensing.parse_license(raw, public_key_pem=public_pem)

    def test_missing_signature_is_rejected(self):
        private, public_pem = _keypair()
        payload = json.dumps(_claims(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        raw = json.dumps({"payload": payload}).encode("utf-8")
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.parse_license(raw, public_key_pem=public_pem)
        self.assertIn("توقيع", str(ctx.exception))

    def test_signature_not_base64_is_rejected(self):
        private, public_pem = _keypair()
        payload = json.dumps(_claims(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        raw = json.dumps({"payload": payload, "signature": "!!!"}).encode("utf-8")
        with self.assertRaises(licensing.LicenseError):
            licensing.parse_license(raw, public_key_pem=public_pem)

    def test_not_json_is_rejected(self):
        _, public_pem = _keypair()
        with self.assertRaises(licensing.LicenseError):
            licensing.parse_license(b"not a license", public_key_pem=public_pem)

    def test_payload_without_customer_is_rejected(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(customer=""))
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.parse_license(raw, public_key_pem=public_pem)
        self.assertIn("عميل", str(ctx.exception))

    def test_placeholder_public_key_fails_loudly(self):
        """مفتاح نائب أو تالف لا يمرّر أي ترخيص — بل رسالة عربية عن المفتاح."""
        placeholder = "-----BEGIN PUBLIC KEY-----\nREPLACE-WITH-A-REAL-PUBLIC-KEY\n-----END PUBLIC KEY-----"
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.parse_license(b'{"payload":"{}","signature":"AAAA"}', public_key_pem=placeholder)
        self.assertIn("مفتاح", str(ctx.exception))

    def test_real_key_rejects_foreign_signature(self):
        """التوقيع بمفتاح آخر لا يُقبل بالمفتاح العام المترجم في البرنامج."""
        other, _ = _keypair()
        raw = _document(other, _claims())
        with self.assertRaises(licensing.LicenseError):
            licensing.parse_license(raw)


class CheckLicenseTests(SimpleTestCase):
    """الانتهاء وارتباط الجهاز — بعد توقيع سليم."""

    def test_expired_license_is_rejected(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(expires="2026-12-12"))
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.check_license(raw, public_key_pem=public_pem, today=TODAY)
        self.assertIn("انتهى", str(ctx.exception))

    def test_expiry_day_itself_is_valid(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(expires=TODAY.isoformat()))
        license_ = licensing.check_license(raw, public_key_pem=public_pem, today=TODAY)
        self.assertEqual(license_.days_left(TODAY), 0)

    def test_perpetual_license_has_no_expiry(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(expires=""))
        license_ = licensing.check_license(raw, public_key_pem=public_pem, today=TODAY)
        self.assertIsNone(license_.expires)
        self.assertIsNone(license_.days_left(TODAY))
        self.assertIn("بلا تاريخ", license_.summary_ar())

    def test_machine_bound_license_requires_matching_id(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(machine="A1B2-C3D4"))
        license_ = licensing.check_license(raw, public_key_pem=public_pem, today=TODAY, machine_id="a1b2-c3d4")
        self.assertEqual(license_.machine, "A1B2-C3D4")
        for given in ("", "other-machine"):
            with self.subTest(given=given):
                with self.assertRaises(licensing.LicenseError):
                    licensing.check_license(raw, public_key_pem=public_pem, today=TODAY, machine_id=given)

    def test_unbound_license_runs_on_any_machine(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(machine=""))
        license_ = licensing.check_license(raw, public_key_pem=public_pem, today=TODAY, machine_id="whatever")
        self.assertEqual(license_.machine, "")

    def test_days_left_counts_forward(self):
        private, public_pem = _keypair()
        raw = _document(private, _claims(expires=(TODAY + timedelta(days=30)).isoformat()))
        license_ = licensing.check_license(raw, public_key_pem=public_pem, today=TODAY)
        self.assertEqual(license_.days_left(TODAY), 30)


class LoadLicenseFileTests(SimpleTestCase):
    """قراءة من القرص: الملف الغائب خطأ ترخيص مفهوم، لا انهيار."""

    def test_missing_file_raises_license_error(self):
        with self.assertRaises(licensing.LicenseError) as ctx:
            licensing.load_license_file("/definitely/not/here/license.json")
        self.assertIn("تعذّر قراءة", str(ctx.exception))

    def test_reads_and_verifies_file(self):
        import tempfile
        from pathlib import Path

        private, public_pem = _keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "license.json"
            path.write_bytes(_document(private, _claims()))
            license_ = licensing.load_license_file(path, public_key_pem=public_pem, today=TODAY)
        self.assertEqual(license_.customer, "شركة النقل الثقيل")
