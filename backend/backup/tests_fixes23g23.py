"""fixes23 G23: رمز التصفير يُقفل ويُحجز ذريًا — طلبان متزامنان بنفس
الرمز لا يمسحان مرتين، وفشل المسح يتراجع بالحجز كاملًا."""

import hashlib
import threading
import time
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone

from backup.models import ResetRequest
from backup.services import BackupError, backup_dir, confirm_reset
from contracting.tests_concurrency import run_concurrent
from core.models import Company, User
from retail.tests import make_company

ADMIN_PASSWORD = "ResetPass123"
TOKEN = "g23-reset-token"


class ResetTokenLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        # البند 92: المسح يشترط وجود نسخة الطلب على القرص بحجمها المسجّل.
        (backup_dir() / "auto.dump").write_bytes(b"x")
        self.addCleanup((backup_dir() / "auto.dump").unlink, True)
        self.req = ResetRequest.objects.create(
            user=self.user,
            token_hash=hashlib.sha256(TOKEN.encode("utf-8")).hexdigest(),
            company_name=self.company.name,
            company_id=self.company.pk,
            backup_filename="auto.dump",
            backup_size=1,
            backup_created_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=10),
        )

    def _confirm(self):
        return confirm_reset(
            User.objects.get(pk=self.user.pk),
            TOKEN,
            ADMIN_PASSWORD,
            self.company.name,
        )

    def test_concurrent_same_token_wipes_once(self):
        calls = []
        lock = threading.Lock()

        def fake_wipe(company, **kwargs):
            with lock:
                calls.append(1)
            time.sleep(0.5)
            return {"total_deleted": 0}

        with patch("backup.services.perform_wipe", side_effect=fake_wipe):
            results = run_concurrent(self._confirm)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertIn("مستخدم من قبل", next(v for k, v in results if k == "err"))
        self.assertEqual(len(calls), 1)
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.used_at)

    def test_failed_wipe_rolls_back_reservation(self):
        with patch(
            "backup.services.perform_wipe",
            side_effect=RuntimeError("wipe failed"),
        ):
            with self.assertRaises(RuntimeError):
                self._confirm()
        self.req.refresh_from_db()
        self.assertIsNone(self.req.used_at)
        self.assertEqual(Company.objects.count(), 1)
        # الرمز ما زال صالحًا لمحاولة ناجحة بعد الفشل.
        with patch("backup.services.perform_wipe", return_value={"total_deleted": 0}):
            self._confirm()
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.used_at)

    def test_used_token_refused_without_second_wipe(self):
        with patch("backup.services.perform_wipe", return_value={"total_deleted": 0}) as wipe:
            self._confirm()
            with self.assertRaises(BackupError):
                self._confirm()
        self.assertEqual(wipe.call_count, 1)
