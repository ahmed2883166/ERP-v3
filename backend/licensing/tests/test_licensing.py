"""اختبارات الترخيص: التحقق من التوقيع، البصمة، الانتهاء، وأوامر الإدارة."""

from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone as dj_timezone

from licensing import checkpoint, guard, state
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


def _local_today():
    # تاريخ المنطقة المحلية للمشروع (لا تاريخ الخادم) — يطابق حارس tests_fixes25g7.
    return dj_timezone.localdate()


def _keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()
    public_b64 = b64e(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    return private, public_b64


PARTS = {"uuid": "aaaaaaaaaaaa", "board": "bbbbbbbbbbbb", "guid": "cccccccccccc"}


def _document(private, *, expires_in=365, grace=7, parts=None, threshold=2, issued=None):
    issued = issued or _local_today()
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

    def _rsa_public_line(self, key):
        numbers = key.public_key().public_numbers()
        return "rsa2048:" + b64e(numbers.n.to_bytes(256, "big")) + ":" + b64e(numbers.e.to_bytes(3, "big"))

    def test_rsa_license_verifies(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        payload = _document(self.private)["payload"]
        signature = key.sign(canonical_payload(payload), padding.PKCS1v15(), hashes.SHA256())
        document = {"format": FORMAT, "alg": "RS256", "key_id": "rsa", "payload": payload, "signature": b64e(signature)}
        info = verify_document(document, self._rsa_public_line(key))
        self.assertEqual(info.customer, "عميل تجريبي")

    def test_rsa_license_with_ed25519_key_is_rejected(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        payload = _document(self.private)["payload"]
        signature = key.sign(canonical_payload(payload), padding.PKCS1v15(), hashes.SHA256())
        document = {"format": FORMAT, "alg": "RS256", "key_id": "rsa", "payload": payload, "signature": b64e(signature)}
        with self.assertRaises(LicenseError):
            verify_document(document, self.public)

    def test_ed25519_license_with_rsa_key_is_rejected(self):
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(LicenseError):
            verify_document(_document(self.private), self._rsa_public_line(key))

    def test_unknown_algorithm_is_rejected(self):
        document = _document(self.private)
        document["alg"] = "HS256"
        with self.assertRaises(LicenseError):
            verify_document(document, self.public)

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
        return info, evaluate(info, today=_local_today(), current_parts=PARTS)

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
        evaluation = evaluate(info, today=_local_today() + timedelta(days=5), current_parts=PARTS)
        self.assertTrue(evaluation.ok)

    def test_expired_beyond_grace_blocks(self):
        info = verify_document(_document(self.private, expires_in=3, grace=10), self.public)
        evaluation = evaluate(info, today=_local_today() + timedelta(days=20), current_parts=PARTS)
        self.assertFalse(evaluation.ok)
        self.assertEqual(evaluation.reason, "expired")

    def test_other_machine_blocks(self):
        info = verify_document(_document(self.private), self.public)
        evaluation = evaluate(
            info, today=_local_today(), current_parts={"uuid": "111111111111", "board": "222222222222"}
        )
        self.assertFalse(evaluation.ok)
        self.assertEqual(evaluation.reason, "fingerprint")

    def test_clock_rollback_blocks(self):
        info = verify_document(_document(self.private), self.public)
        evaluation = evaluate(
            info,
            today=_local_today() - timedelta(days=10),
            current_parts=PARTS,
            last_seen=_local_today(),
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


class StateCheckpointTests(SimpleTestCase):
    """ملفات الحالة: لا تُكتب قيمة أقدم من المحفوظة، وتقرأ الصيغة القديمة."""

    def test_write_only_advances(self):
        with TemporaryDirectory() as tmp:
            path = state.state_path(tmp) if hasattr(state, "state_path") else Path(tmp) / state.STATE_NAME
            newer = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)
            older = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
            self.assertTrue(state.write_moment(path, newer))
            self.assertFalse(state.write_moment(path, older))
            self.assertEqual(state.read_moment(path), newer)

    def test_legacy_date_format_is_read(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / state.STATE_NAME
            path.write_text(json.dumps({"last_seen": "2026-12-12"}), encoding="utf-8")
            self.assertEqual(state.read_moment(path), datetime(2026, 12, 12, tzinfo=timezone.utc))

    def test_paths_cover_several_places(self):
        paths = state.state_paths(backup_dir="/a", license_dir="/b", home=True)
        self.assertGreaterEqual(len(paths), 2)
        self.assertEqual(len(set(paths)), len(paths))


class ClockWitnessTests(SimpleTestCase):
    """الحكم على الشهود: يرفض عند رجوع واضح ويتسامح مع فروق صغيرة."""

    def setUp(self):
        self.now = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)

    def test_small_skew_is_tolerated(self):
        witness = checkpoint.Witness("db_checkpoint", self.now + timedelta(hours=2), "test")
        self.assertIsNone(checkpoint.evaluate([witness], self.now))

    def test_clear_rollback_is_flagged(self):
        witness = checkpoint.Witness("audit_log", self.now + timedelta(days=5), "test")
        self.assertIs(checkpoint.evaluate([witness], self.now), witness)

    def test_strongest_witness_wins(self):
        weak = checkpoint.Witness("state_file", self.now + timedelta(days=3), "a")
        strong = checkpoint.Witness("audit_log", self.now + timedelta(days=9), "b")
        self.assertIs(checkpoint.evaluate([weak, strong], self.now), strong)

    def test_missing_witnesses_are_ignored(self):
        self.assertIsNone(checkpoint.evaluate([checkpoint.Witness("audit_log", None, "غير متاح")], self.now))


class CommandTests(SimpleTestCase):
    def setUp(self):
        self.private, self.public = _keypair()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.lic"

    def _settings(self, **extra):
        values = {
            "LICENSE_FILE": str(self.license_path),
            "LICENSE_PUBLIC_KEY": self.public,
            "LICENSING_DB_WITNESS": False,
            "LICENSING_HOME_WITNESS": False,
        }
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


class ClockDatabaseTests(TestCase):
    """شاهد قاعدة البيانات: نقطة تفتيش أو حدث تدقيق في المستقبل يمنع التشغيل."""

    def setUp(self):
        self.private, self.public = _keypair()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        current = collect_parts()
        if not current:
            self.skipTest("لا بصمة جهاز في هذه البيئة")
        self.license_path = Path(self.tmp.name) / "license" / "license.lic"
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        document = _document(self.private, parts=current, threshold=max(1, len(current)))
        self.license_path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        self.override = override_settings(
            LICENSE_FILE=str(self.license_path),
            LICENSE_PUBLIC_KEY=self.public,
            LICENSING_DB_WITNESS=True,
            LICENSING_HOME_WITNESS=False,
            BACKUP_DIR=str(Path(self.tmp.name) / "backups"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

    def test_valid_license_records_checkpoint(self):
        from licensing.models import LicenseCheckpoint

        result = guard.status(force=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(LicenseCheckpoint.objects.count(), 1)

    def test_future_checkpoint_blocks_with_clock(self):
        from licensing.models import LicenseCheckpoint

        future = dj_timezone.now() + timedelta(days=30)
        LicenseCheckpoint.objects.create(pk=1, last_seen=future, first_seen=future, seen_count=1)
        result = guard.status(force=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "clock")
        self.assertIn("رجعت", result["message"])

    def test_future_audit_event_blocks_with_clock(self):
        from audit.models import AuditLog

        entry = AuditLog.objects.create(action="create", resource_type="licensing-test", label="اختبار")
        future = dj_timezone.now() + timedelta(days=40)
        with connection.cursor() as cursor:
            cursor.execute("UPDATE audit_auditlog SET created_at = %s WHERE id = %s", [future, entry.pk])
        result = guard.status(force=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "clock")
