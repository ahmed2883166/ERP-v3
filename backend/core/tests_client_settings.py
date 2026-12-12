"""اختبارات قيم وضع العميل (core/client_settings.py): كوكيز HTTP و PG_BIN_DIR."""

import os

from django.test import SimpleTestCase

from core.client_settings import pg_bin_dir, prepend_pg_bin, secure_cookies_enabled


class SecureCookiesTests(SimpleTestCase):
    """المفتاح محافظ: غير مضبوط يعني نفس السلوك القديم (Secure في الإنتاج)."""

    def test_unset_keeps_production_default(self):
        self.assertTrue(secure_cookies_enabled(None, debug=False, testing=False))
        self.assertTrue(secure_cookies_enabled("", debug=False, testing=False))

    def test_false_disables_secure_flag(self):
        for raw in ("false", "0", "no", "off", "FALSE", " false "):
            with self.subTest(raw=raw):
                self.assertFalse(secure_cookies_enabled(raw, debug=False, testing=False))

    def test_true_keeps_secure_flag(self):
        for raw in ("true", "1", "yes", "on"):
            with self.subTest(raw=raw):
                self.assertTrue(secure_cookies_enabled(raw, debug=False, testing=False))

    def test_unknown_value_falls_back_to_secure(self):
        self.assertTrue(secure_cookies_enabled("maybe", debug=False, testing=False))

    def test_debug_and_tests_never_mark_cookies_secure(self):
        self.assertFalse(secure_cookies_enabled("true", debug=True, testing=False))
        self.assertFalse(secure_cookies_enabled("true", debug=False, testing=True))


class PgBinDirTests(SimpleTestCase):
    """مجلد pg_dump: لا يُضاف مرتين، ولا يمسّ شيئًا حين يكون فاضيًا."""

    def test_empty_means_no_change(self):
        environ = {"PATH": "/usr/bin"}
        self.assertIsNone(prepend_pg_bin(environ))
        self.assertEqual(environ["PATH"], "/usr/bin")
        self.assertIsNone(pg_bin_dir(""))

    def test_prepends_once(self):
        environ = {"PATH": "/usr/bin" + os.pathsep + "/bin", "PG_BIN_DIR": "/opt/pg/bin"}
        self.assertEqual(prepend_pg_bin(environ), "/opt/pg/bin")
        self.assertEqual(environ["PATH"], "/opt/pg/bin" + os.pathsep + "/usr/bin" + os.pathsep + "/bin")
        self.assertIsNone(prepend_pg_bin(environ))
        self.assertEqual(environ["PATH"].count("/opt/pg/bin"), 1)

    def test_existing_entry_is_not_duplicated(self):
        environ = {"PATH": "/opt/pg/bin" + os.pathsep + "/usr/bin", "PG_BIN_DIR": "/opt/pg/bin/"}
        self.assertIsNone(prepend_pg_bin(environ))
        self.assertEqual(environ["PATH"], "/opt/pg/bin" + os.pathsep + "/usr/bin")

    def test_empty_path_gets_directory(self):
        environ = {"PATH": "", "PG_BIN_DIR": "C:\\Program Files\\PostgreSQL\\19\\bin"}
        self.assertEqual(prepend_pg_bin(environ), "C:\\Program Files\\PostgreSQL\\19\\bin")
        self.assertEqual(environ["PATH"], "C:\\Program Files\\PostgreSQL\\19\\bin")

    def test_explicit_argument_wins_over_environment(self):
        environ = {"PATH": "/usr/bin", "PG_BIN_DIR": "/wrong"}
        self.assertEqual(prepend_pg_bin(environ, "/right/bin"), "/right/bin")
        self.assertTrue(environ["PATH"].startswith("/right/bin"))
