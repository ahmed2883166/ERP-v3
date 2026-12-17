"""بندا ٨ و١٠: التحقق كان يقبل نسخة غير مشفرة ثم ترفضها الاستعادة بعد
استهلاك الرمز؛ وسطر تدقيق «اكتملت الاستعادة» كان بلا فاعل.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from backup.models import RestoreRequest
from backup.services import BACKUP_MAGIC, _hash_token, confirm_restore, validate_backup
from core.models import User


class ValidateBackupEncryptionTests(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "old.dump"
        self.path.write_bytes(BACKUP_MAGIC + b"\x00" * 64)

    def tearDown(self):
        self._tmp.cleanup()

    @override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=False)
    def test_unencrypted_dump_is_refused_at_validation(self):
        ok, reason = validate_backup(self.path)
        self.assertFalse(ok)
        self.assertIn("غير مشفرة", reason)


class RestoreCompletedAuditActorTests(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.staged = Path(self._tmp.name) / "staged.dump"
        self.staged.write_bytes(b"x" * 32)
        self.user = User.objects.create_superuser(
            username="restore-actor", password="pass12345", email="r@example.test"
        )
        self.token = "tok-deep-s6"
        self.request_row = RestoreRequest.objects.create(
            user=self.user,
            token_hash=_hash_token(self.token),
            filename="staged.dump",
            staged_path=str(self.staged),
            size_bytes=self.staged.stat().st_size,
            sha256=hashlib.sha256(self.staged.read_bytes()).hexdigest(),
            database_name="erp_deep_s6",
            expires_at=timezone.now() + timezone.timedelta(minutes=10),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_completed_event_records_the_actor(self):
        result = {"database": "erp_deep_s6", "previous_database": "erp_prev"}
        with (
            mock.patch("backup.services.perform_restore", return_value=dict(result)),
            mock.patch("backup.services.log_action") as log_action,
        ):
            confirm_restore(self.user, self.token, "pass12345", "erp_deep_s6")
        completed = [
            call for call in log_action.call_args_list if (call.kwargs.get("details") or {}).get("stage") == "completed"
        ]
        self.assertTrue(completed, log_action.call_args_list)
        details = completed[0].kwargs["details"]
        self.assertEqual(details.get("actor_id"), self.user.pk)
        self.assertEqual(details.get("actor_username"), self.user.username)
