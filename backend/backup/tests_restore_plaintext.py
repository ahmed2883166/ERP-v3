"""مسار نجاح الاستعادة الكامل من ملف مشفّر — من الفك حتى التبديل.

بند تدقيق ١٨/١٢/٢٠٢٦ (حرج): `perform_restore` كان يفكّ الملف المشفّر ثم
ينادي `validate_backup` و`_restore_plain_to_database` **بلا
allow_plaintext=True**، فيرفض الملف المفكوك على أنه «نسخة قديمة غير مشفرة».
النتيجة: الاستعادة من داخل البرنامج لا تعمل أبدًا بالإعداد الافتراضي،
والاختبارات كانت تغطي الرفض وحده فلا تكشفه.

هنا يُثبت المسار الكامل: نسخة مشفّرة حقيقية → فك → تحقق → استعادة في قاعدة
جديدة → تحقق من البيانات — مع تعطيل التبديل وحده (لا تلمس قاعدة الاختبار).
"""

import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase, override_settings

from backup import services
from backup.tests import _scratch_conn
from retail.models import Product
from retail.tests import make_company
import os
import tempfile

KEY_A = base64.urlsafe_b64encode(b"restore-success-key".ljust(32, b"_")[:32]).decode()


@override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class EncryptedRestoreSuccessPathTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backup = Path(self.tmp.name) / "erp-v3-backup-20261218_000000_000000-abcdef01.dump"
        services.write_encrypted_backup(self.backup)
        self.addCleanup(self._drop_restored)

    def _drop_restored(self):
        for name in getattr(self, "restored_dbs", []):
            services._drop_database_quiet(name)

    def test_encrypted_backup_restores_to_a_new_database(self):
        swapped = {}

        def fake_swap(target, tmp_db, prev_db):
            swapped.update(target=target, tmp_db=tmp_db, prev_db=prev_db)

        with patch.object(services, "_swap_databases", side_effect=fake_swap):
            result = services.perform_restore(self.backup, actor=self.user)

        self.restored_dbs = [swapped["tmp_db"]]
        # الفك والتحقق والاستعادة وصلوا فعلا للتبديل — لا رفض «نسخة غير مشفرة».
        self.assertTrue(result["encrypted"])
        self.assertFalse(result["legacy_unencrypted"])
        self.assertNotEqual(swapped["tmp_db"], swapped["prev_db"])
        self.assertTrue(swapped["tmp_db"].startswith(f"{swapped['target']}_restore_c"))
        self.assertTrue(swapped["prev_db"].startswith(f"{swapped['target']}_prev_c"))
        # البيانات وصلت للقاعدة الجديدة فعلا، لا مجرد نجاح بلا محتوى.
        with _scratch_conn(swapped["tmp_db"]) as conn:
            self.assertEqual(conn.execute("SELECT name FROM core_company").fetchone()[0], self.company.name)
            self.assertEqual(conn.execute("SELECT count(*) FROM retail_product").fetchone()[0], 1)

    def test_legacy_plaintext_still_needs_the_setting(self):
        """الملف غير المشفّر يبقى خاضعًا للسياسة — العلم لا يفتحه."""
        plain = Path(self.tmp.name) / "erp-v3-backup-plain.dump"
        services.run_pg_dump(plain)
        with self.assertRaises(services.BackupError):
            services.perform_restore(plain, actor=self.user)


@override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
class PreviousDatabasePruneTests(TransactionTestCase):
    """قواعد الرجوع لا تتراكم: يُحتفظ بالأحدث وحدها بعد نجاح التبديل."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.target = services.db_settings()["NAME"]
        self.created = []

    def tearDown(self):
        for name in self.created:
            services._drop_database_quiet(name)

    def _make_prev(self, stamp):
        name = f"{self.target}_prev_c1_{stamp}_abcdef01"
        services._create_database(name)
        self.created.append(name)
        return name

    def test_only_the_newest_previous_database_is_kept(self):
        older = self._make_prev("20260101_000000")
        newest = self._make_prev("20261218_120000")
        dropped = services._prune_previous_databases(self.target, keep=1)
        remaining = services._previous_databases(self.target)
        self.assertEqual(remaining, [newest])
        self.assertIn(older, dropped)

    def test_the_database_just_created_is_never_dropped(self):
        self._make_prev("20260101_000000")
        protected = self._make_prev("20250101_000000")  # اسم أقدم من الموجود
        services._prune_previous_databases(self.target, keep=1, protect=protected)
        self.assertIn(protected, services._previous_databases(self.target))


class RestorePlaintextFlagTests(SimpleTestCase):
    """العلم يمرَّر من perform_restore إلى التحقق والاستعادة معًا."""

    def test_flag_reaches_validate_and_restore(self):
        seen = {}

        def fake_validate(path, *, allow_plaintext=False):
            seen["validate"] = allow_plaintext
            return True, ""

        def fake_restore(path, target_db, *, allow_plaintext=False):
            seen["restore"] = allow_plaintext

        with (
            patch.object(services, "validate_backup", side_effect=fake_validate),
            patch.object(services, "_restore_plain_to_database", side_effect=fake_restore),
            patch.object(services, "_swap_databases"),
            patch.object(services, "db_settings", return_value={"NAME": "erp_v3"}),
        ):
            services._perform_restore_plain(Path(_tmp_path("plain.dump")), "b.dump", company_id=3, allow_plaintext=True)

        self.assertEqual(seen, {"validate": True, "restore": True})
