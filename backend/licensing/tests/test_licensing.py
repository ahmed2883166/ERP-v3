"""اختبارات الترخيص: التحقق من التوقيع، البصمة، الانتهاء، وأوامر الإدارة."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from licensing import guard, state
from licensing.fingerprint import collect_parts, digest, fingerprint_document, normalize
from licensing.verify import (
    FORMAT,
    LicenseError,
    b64e,
    canonical_payload,
    evaluate,
    match_fingerprint,
    verify_document,
)


def _keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()
    public_b64 = b64e(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    return private, public_b64


PARTS = {"uuid": "aaaaaaaaaaaa", "board": "bbbbbbbbbbbb", "guid": "cccccccccccc"}


def _document(private, *, expires_in=365, grace=7, parts=None, threshold=2, issued=None):
    issued = issued or date.today()
    payload = {
        "lic_id": "LIC-TEST-1",
        "customer": "عميل تجريبي",
        "edition": "standard",
        "issued_on": issued.isoformat(),
        "expires_on": (issued + timedelta(days=expires_in)).isoformat(),
        "grace_days": grace,
        "max_users": 5,
        "max_branches": 1,
        "fingerprint": {"threshold": threshold, "parts": dict(parts or PARTS)},
        "features": ["core"],
    }
    signature = private.sign(canonical_payload(payload))
    return {"format": FORMAT, "alg": "Ed25519", "key_id": "test", "payload": payload, "signature": b64e(signature)}


class VerifyTests(SimpleTestCase):
    def setUp(self):
        self.private, self.public = _keypair()

    def test_valid_document_verifies(self):
        info = verify_document(_document(self.private), self.public)
        self.assertEqual(info.customer, "عميل تجريبي")
        self.assertEqual(info.threshold, 2)

    def test_tampered_payload_is_rejected(self):
        document = _document(self.private)
        document["payload"]["max_users"] = 500
        with self.assertRaises(LicenseError):
            verify_document(document, self.public)

    def test_other_key_is_rejected(self):
        other, _ = _keypair()
        with self.assertRaises(LicenseError):
            verify_document(_document(other), self.public)

    def test_missing_public_key_is_rejected(self):
        with self.assertRaises(LicenseError):
            verify_document(_document(self.private), "")

    def test_unknown_format_is_rejected(self):
        document = _document(self.private)
        document["format"] = "something-else/9"
        with self.assertRaises(LicenseError):
            verify_document(document, self.public)

    def test_document_without_fingerprint_is_rejected(self):
        document = _document(self.private, parts={"uuid": ""})
        with self.assertRaises(LicenseError):
            verify_document(document, self.public)


class FingerprintMatchTests(SimpleTestCase):
    def setUp(self):
        self.private, self.public = _keypair()
        self.info = verify_document(_document(self.private), self.public)

    def test_two_of_three_parts_are_enough(self):
        ok, matched, required = match_fingerprint(self.info, {"uuid": PARTS["uuid"], "board": PARTS["board"]})
        self.assertTrue(ok)
        self.assertEqual((matched, required), (2, 2))

    def test_single_matching_part_is_not_enough(self):
        ok, matched, _ = match_fingerprint(self.info, {"uuid": PARTS["uuid"], "board": "ffffffffffff"})
        self.assertFalse(ok)
        self.assertEqual(matched, 1)

    def test_empty_current_parts_never_match(self):
        ok, matched, _ = match_fingerprint(self.info, {})
        self.assertFalse(ok)
        self.assertEqual(matched, 0)


class EvaluateTests(SimpleTestCase):
    def setUp(self):
        self.private, self.public = _keypair()

    def _evaluate(self, **kwargs):
        info = verify_document(_document(self.private, **kwargs), self.public)
        return info, evaluate(info, today=date.today(), current_parts=PARTS)

    def test_fresh_license_is_ok(self):
        _, evaluation = self._evaluate()
        self.assertTrue(evaluation.ok)
        self.assertEqual(evaluation.reason, "ok")
        self.assertGreater(evaluation.days_left, 30)

    def test_expiring_license_carries_a_warning(self):
        _, evaluation = self._evaluate(expires_in=10)
        self.assertTrue(evaluation.ok)
        self.assertIn("ينتهي", evaluation.warning)

    def test_expired_inside_grace_still_runs(self):
        info = verify_document(_document(self.private, expires_in=3, grace=10), self.public)
        evaluation = evaluate(info, today=date.today() + timedelta(days=5), current_parts=PARTS)
        self.assertTrue(evaluation.ok)

    def test_expired_beyond_grace_blocks(self):
        info = verify_document(_document(self.private, expires_in=3, grace=10), self.public)
        evaluation = evaluate(info, today=date.today() + timedelta(days=20), current_parts=PARTS)
        self.assertFalse(evaluation.ok)
        self.assertEqual(evaluation.reason, "expired")

    def test_other_machine_blocks(self):
        info = verify_document(_document(self.private), self.public)
        evaluation = evaluate(info, today=date.today(), current_parts={"uuid": "111111111111", "board": "222222222222"})
        self.assertFalse(evaluation.ok)
        self.assertEqual(evaluation.reason, "fingerprint")

    def test_clock_rollback_blocks(self):
        info = verify_document(_document(self.private), self.public)
        evaluation = evaluate(
            info,
            today=date.today() - timedelta(days=10),
            current_parts=PARTS,
            last_seen=date.today(),
        )
        self.assertFalse(evaluation.ok)
        self.assertEqual(evaluation.reason, "clock")


class FingerprintTests(SimpleTestCase):
    def test_placeholder_values_are_dropped(self):
        for value in ("", "  ", "To Be Filled By O.E.M.", "Default string", "00000000"):
            self.assertEqual(normalize(value), "", value)

    def test_values_are_normalised(self):
        self.assertEqual(normalize(" 4c-4d-4f "), "4C-4D-4F")

    def test_digest_is_stable_and_short(self):
        self.assertEqual(digest("ABC"), digest("ABC"))
        self.assertEqual(len(digest("ABC")), 12)
        self.assertNotEqual(digest("ABC"), digest("ABD"))

    def test_document_shape(self):
        document = fingerprint_document(3)
        self.assertEqual(document["threshold"], 3)
        self.assertIsInstance(document["parts"], dict)


class StateTests(SimpleTestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as tmp:
            path = state.state_path(tmp)
            self.assertIsNone(state.read_last_seen(path))
            state.write_last_seen(path, date(2026, 12, 12))
            self.assertEqual(state.read_last_seen(path), date(2026, 12, 12))


class CommandTests(SimpleTestCase):
    def setUp(self):
        self.private, self.public = _keypair()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.lic"

    def _settings(self, **extra):
        values = {"LICENSE_FILE": str(self.license_path), "LICENSE_PUBLIC_KEY": self.public}
        values.update(extra)
        return override_settings(**values)

    def _write(self, document):
        source = Path(self.tmp.name) / "incoming.lic"
        source.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return source

    def test_status_reports_missing_file(self):
        with self._settings():
            self.assertEqual(guard.status(force=True)["reason"], "missing")

    def test_install_rejects_bad_signature(self):
        document = _document(self.private)
        document["payload"]["max_users"] = 999
        source = self._write(document)
        with self._settings(), self.assertRaises(CommandError):
            call_command("license_install", file=str(source))
        self.assertFalse(self.license_path.exists())

    def test_install_rejects_other_machine(self):
        source = self._write(_document(self.private, parts={"uuid": "111111111111"}))
        with self._settings(), self.assertRaises(CommandError):
            call_command("license_install", file=str(source))

    def test_install_and_status_on_this_machine(self):
        current = collect_parts()
        if not current:
            self.skipTest("لا بصمة جهاز في هذه البيئة")
        source = self._write(_document(self.private, parts=current, threshold=max(1, len(current))))
        with self._settings():
            call_command("license_install", file=str(source))
            self.assertTrue(self.license_path.exists())
            self.assertTrue(guard.status(force=True)["ok"])

    def test_fingerprint_command_prints_json(self):
        out = io.StringIO()
        call_command("license_fingerprint", json=True, stdout=out)
        parsed = json.loads(out.getvalue())
        self.assertIn("parts", parsed)
        self.assertIn("threshold", parsed)
