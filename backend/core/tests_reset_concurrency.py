"""RISK-018: طلبا إعادة تعيين متزامنان بالرمز نفسه — واحد فقط ينجح."""

import hashlib
import threading
from datetime import timedelta

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import PasswordResetToken, User


class ResetPasswordConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_reset_same_token_only_one_succeeds(self):
        user = User.objects.create_user(username="admin", password="pass1234", role=User.Role.ADMIN)
        PasswordResetToken.objects.create(
            user=user,
            token_hash=hashlib.sha256(b"raw-token").hexdigest(),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        results = []

        def worker(password):
            try:
                resp = APIClient().post(
                    "/api/auth/reset-password/",
                    {"token": "raw-token", "new_password": password, "confirm_password": password},
                    format="json",
                )
                results.append((resp.status_code, password))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(f"newpass{i}23",)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(code for code, _ in results), [200, 400], results)
        winner = next(password for code, password in results if code == 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password(winner))
