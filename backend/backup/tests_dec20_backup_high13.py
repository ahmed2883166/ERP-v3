"""بند ١٣٨ (عالية): استعادة قاعدة كاملة بلا إبطال الجلسات والرموز.

`_perform_restore_plain` كان يبدّل القاعدة وينتهي. القاعدة المستعادة نسخة
من وقت أخذ النسخة، فكل ما بُني بعدها على «من سجّل دخوله» يعود:
جلسة أُبطلت بعد النسخة ترجع صالحة، ورمز واجهة محذوف يرجع يعمل، وتحدي
مصادقة معلّق يرجع كأنه حيّ. `WIPE_EXCLUDE_TABLES` بيعالج ده في مسار
التصفير فقط، مش في الاستعادة.

الإصلاح: بعد نجاح التبديل مباشرةً تُحذف جداول الجلسات والرموز من القاعدة
المستعادة، ويُبلَّغ المستخدم بصراحة أن كل من سجّل دخوله لازم يعيد الدخول.
"""

import inspect

from django.contrib.sessions.models import Session
from django.test import TransactionTestCase

from backup import services
from retail.tests import make_company


class RestoreSessionInvalidationTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _session(self, key):
        Session.objects.create(session_key=key, session_data="e30=", expire_date="2030-01-01T00:00:00Z")

    def test_sessions_are_deleted(self):
        self._session("before-restore-1")
        self._session("before-restore-2")
        self.assertEqual(Session.objects.count(), 2)
        cleared = services.invalidate_restored_sessions()
        self.assertEqual(Session.objects.count(), 0, "جلسات ما زالت صالحة بعد الاستعادة")
        self.assertIn("django_session", cleared)

    def test_missing_tables_do_not_break_the_restore(self):
        """تثبيت بلا authtoken/mfa: الجدول الغائب يُتخطى، لا يفشل الاستعادة."""
        cleared = services.invalidate_restored_sessions()
        self.assertIsInstance(cleared, dict)

    def test_tokens_are_cleared_too(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('authtoken_token') IS NOT NULL, "
                "to_regclass('core_mfachallenge') IS NOT NULL"
            )
            has_token, has_challenge = cursor.fetchone()
        cleared = services.invalidate_restored_sessions()
        if has_token:
            self.assertIn("authtoken_token", cleared)
        if has_challenge:
            self.assertIn("core_mfachallenge", cleared)

    def test_restore_path_calls_it_right_after_the_swap(self):
        """الموضع هو المهم: قبل التبديل نكون على القاعدة القديمة."""
        source = inspect.getsource(services._perform_restore_plain)
        swap_at = source.index("_swap_databases(")
        invalidate_at = source.index("invalidate_restored_sessions()")
        self.assertLess(swap_at, invalidate_at, "الإبطال قبل التبديل — يحذف جلسات القاعدة القديمة فقط")

    def test_user_is_told_about_the_logout(self):
        """إبلاغ لا تحذير: مفتاح مستقل في التقرير، وليس داخل warnings."""
        source = inspect.getsource(services._perform_restore_plain)
        self.assertIn('"sessions_invalidated": cleared', source, "التقرير لا يحمل نتيجة إبطال الجلسات")

    def test_failed_invalidation_becomes_a_visible_warning(self):
        """فشل الإبطال = جلسات قديمة قد تكون صالحة: يقولها صراحةً."""
        source = inspect.getsource(services._perform_restore_plain)
        self.assertIn("تعذّر إبطال جلسات الدخول", source)
