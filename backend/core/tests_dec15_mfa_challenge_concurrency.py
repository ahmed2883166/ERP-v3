"""تحدّي MFA واحد لا يفتح جلستين: استهلاكه تحديث شرطي ذري.

طلبَان متزامنان برمزَي استرجاع مختلفين على نفس التحدّي: واحد فقط ينجح،
والآخر يُرفض بانتهاء التحدّي، والرمز الخاسر لا يُحرق.
"""

from __future__ import annotations

import threading

from django.db import connection
from django.test import TransactionTestCase

from core import mfa
from core.models import MfaRecoveryCode
from core.tests_mfa import code_at, enroll, make_user


class MfaChallengeConcurrencyTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    def setUp(self):
        self.user = make_user("user-mfa-race")
        self.device, self.codes = enroll(self.user)
        challenge, raw = mfa.create_challenge(self.user, ip="127.0.0.1")
        self.challenge = challenge
        self.token = raw

    def test_two_recovery_codes_on_one_challenge_open_exactly_one_session(self):
        barrier = threading.Barrier(2)
        results = []

        def attempt(code):
            barrier.wait(timeout=10)
            try:
                mfa.use_recovery_code(self.token, code)
                results.append("ok")
            except mfa.MfaError as exc:
                results.append(exc.code)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=attempt, args=(self.codes[0],)),
            threading.Thread(target=attempt, args=(self.codes[1],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(results.count("challenge_used"), 1, results)
        self.challenge.refresh_from_db()
        self.assertIsNotNone(self.challenge.consumed_at)
        # رمز واحد استُهلك فقط؛ الخاسر لم يُحرق.
        used = MfaRecoveryCode.objects.filter(user=self.user, used_at__isnull=False).count()
        self.assertEqual(used, 1)
        self.assertEqual(mfa.recovery_codes_left(self.user), mfa.RECOVERY_CODE_COUNT - 1)

    def test_consumed_challenge_refuses_a_later_recovery_code(self):
        mfa.use_recovery_code(self.token, self.codes[0])
        with self.assertRaises(mfa.MfaError) as caught:
            mfa.use_recovery_code(self.token, self.codes[1])
        self.assertEqual(caught.exception.code, "challenge_used")
        self.assertEqual(MfaRecoveryCode.objects.filter(user=self.user, used_at__isnull=False).count(), 1)

    def test_two_totp_codes_on_one_challenge_open_exactly_one_session(self):
        barrier = threading.Barrier(2)
        results = []

        def attempt(code):
            barrier.wait(timeout=10)
            try:
                mfa.verify_challenge(self.token, code)
                results.append("ok")
            except mfa.MfaError as exc:
                results.append(exc.code)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=attempt, args=(code_at(self.device, 1),)),
            threading.Thread(target=attempt, args=(code_at(self.device, 2),)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(len(results), 2, results)
        self.challenge.refresh_from_db()
        self.assertIsNotNone(self.challenge.consumed_at)
