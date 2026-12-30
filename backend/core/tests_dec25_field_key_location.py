"""مفتاح تشفير الحقول خارج مجلد النسخ (بند ٢٥/١٢/٢٠٢٦).

الافتراضي القديم كان `BACKUP_DIR/field_encryption.key`: مجلد النسخ هو ما
يُنسخ إلى قرص آخر أو سحابة، فمفتاح فك الرقم القومي والحساب البنكي يسافر مع
النسخ المشفّرة نفسها. هذه الاختبارات تثبّت المكان الجديد، ونقل المفتاح
القديم بلا فقدان قيمته، وبقاء المسار الصريح شغّالًا.
"""

import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from core.encryption_key import (
    KEY_FILENAME,
    _adopt_legacy_key_file,
    _backup_dir_key_path,
    key_file_path,
    resolve_field_encryption_key,
)

LEGACY_KEY = "L" * 44
NEW_KEY = "N" * 44


class FieldKeyLocationTests(SimpleTestCase):
    def _settings(self, tmp):
        base = Path(tmp) / "app"
        base.mkdir()
        backups = Path(tmp) / "backups"
        backups.mkdir()
        # مجلد المفاتيح صار خارج مجلد البرنامج (قرار ٣٠/١٢/٢٠٢٦): هنا مجلد
        # صريح داخل الـtmp حتى لا يُكتب شيء في مجلد المستخدم الحقيقي.
        return (
            base,
            backups,
            override_settings(
                BASE_DIR=base,
                BACKUP_DIR=str(backups),
                FIELD_ENCRYPTION_KEY_FILE="",
                ERP_KEYS_DIR=str(base / "keys"),
            ),
        )

    def test_default_path_is_outside_backup_dir(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            with over:
                path = key_file_path()
            self.assertEqual(path, base / "keys" / "field_encryption.key")
            self.assertNotIn(backups, path.parents)

    def test_production_default_is_outside_the_program_folder(self):
        """الافتراضي في التشغيل الحقيقي (لا اختبار): مجلد بيانات المستخدم،
        وليس BASE_DIR/keys الذي يُستبدل في التحديث."""
        with TemporaryDirectory() as tmp:
            base, _backups, _over = self._settings(tmp)
            with (
                override_settings(BASE_DIR=base, TESTING=False, ERP_KEYS_DIR=""),
                patch.dict("os.environ", {"XDG_DATA_HOME": str(Path(tmp) / "xdg")}, clear=False),
            ):
                path = key_file_path()
        self.assertNotIn(base, path.parents, "مفتاح الحقول لا يُحفظ داخل مجلد البرنامج")
        self.assertTrue(str(path).startswith(str(Path(tmp) / "xdg")))

    def test_generated_key_lands_outside_backup_dir(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            with over:
                key, origin = resolve_field_encryption_key("")
                path = key_file_path()
                self.assertEqual(origin, "generated")
                self.assertTrue(path.is_file())
                self.assertEqual(path.read_text(encoding="utf-8").strip(), key)
                self.assertFalse((backups / "field_encryption.key").exists())

    def test_legacy_key_is_moved_out_with_same_value(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with over:
                key, origin = resolve_field_encryption_key("")
                path = key_file_path()
                self.assertEqual((key, origin), (LEGACY_KEY, "file"))
                self.assertTrue(path.is_file())
                self.assertEqual(path.read_text(encoding="utf-8").strip(), LEGACY_KEY)
                self.assertFalse(legacy.exists())
                self.assertEqual(_backup_dir_key_path(), legacy)

    def test_duplicate_legacy_key_is_removed(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            new = base / "keys" / "field_encryption.key"
            new.parent.mkdir(parents=True)
            new.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(NEW_KEY + "\n", encoding="utf-8")
            with over:
                key, origin = resolve_field_encryption_key("")
            self.assertEqual((key, origin), (NEW_KEY, "file"))
            self.assertFalse(legacy.exists())
            self.assertTrue(new.is_file())

    def test_conflicting_legacy_key_is_kept_and_warned(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            new = base / "keys" / "field_encryption.key"
            new.parent.mkdir(parents=True)
            new.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with over, self.assertLogs("core.encryption_key", level="WARNING"):
                key, _origin = resolve_field_encryption_key("")
            self.assertEqual(key, NEW_KEY)
            self.assertTrue(legacy.is_file(), "لا يُحذف مفتاح مختلف على عمى")

    def test_failed_move_uses_key_another_process_moved(self):
        """نقل فشل لأن عملية أخرى سبقتنا: يُستخدم مفتاحها، ولا يُولَّد مفتاح ثانٍ."""
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            path = base / "keys" / "field_encryption.key"

            def _lost_race(src, dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(LEGACY_KEY + "\n", encoding="utf-8")
                raise OSError("سبقتنا عملية أخرى")

            with over, patch("core.encryption_key._move_file", side_effect=_lost_race):
                key, origin = resolve_field_encryption_key("")
            self.assertEqual((key, origin), (LEGACY_KEY, "file"))
            # المكان الجديد يحمل مفتاح العملية الأخرى كما هو — لم يُكتب فوقه
            # مفتاح مولَّد جديد.
            self.assertEqual(path.read_text(encoding="utf-8").strip(), LEGACY_KEY)
            # والقديم باقٍ: تشغيل تالٍ يحذفه كنسخة مكررة (نفس القيمة).
            self.assertTrue(legacy.is_file())

    def test_explicit_path_is_used_and_legacy_left_alone(self):
        with TemporaryDirectory() as tmp:
            base, backups, _over = self._settings(tmp)
            explicit = Path(tmp) / "vault" / "my_field.key"
            explicit.parent.mkdir()
            explicit.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with override_settings(BASE_DIR=base, BACKUP_DIR=str(backups), FIELD_ENCRYPTION_KEY_FILE=str(explicit)):
                key, origin = resolve_field_encryption_key("")
                self.assertEqual(key_file_path(), explicit)
            self.assertEqual((key, origin), (NEW_KEY, "file"))
            self.assertTrue(legacy.is_file())

    def test_explicit_path_inside_backup_dir_warns(self):
        with TemporaryDirectory() as tmp:
            base, backups, _over = self._settings(tmp)
            inside = backups / "field_encryption.key"
            inside.write_text(NEW_KEY + "\n", encoding="utf-8")
            with (
                override_settings(BASE_DIR=base, BACKUP_DIR=str(backups), FIELD_ENCRYPTION_KEY_FILE=str(inside)),
                self.assertLogs("core.encryption_key", level="WARNING"),
            ):
                resolve_field_encryption_key("")


class _Console(io.StringIO):
    """كونسول حقيقي (tty) — الخرج بيظهر للمشغّل ومش بيتحفظ."""

    def isatty(self) -> bool:
        return True


class _Redirected(io.StringIO):
    """خرج محوَّل لملف (خدمة/حزمة) — المفتاح ما ينفعش يتحفظ فيه."""

    def isatty(self) -> bool:
        return False


class LegacyKeyConflictMessageTests(SimpleTestCase):
    """تعارض مفتاحين: المشغّل ياخد السطر الجاهز، والمفتاح ما يتسربش لأي ملف.

    كان التحذير بيقول المسارين بس، والمشغّل واقف مكانه: مش عارف يكتب إيه
    في FIELD_ENCRYPTION_KEY_PREVIOUS. والسطر الجاهز ما ينفعش يروح لملف لوج
    ولا تدقيق ولا API — فيه المفتاح نفسه.
    """

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base = self.root / "app"
        self.base.mkdir()
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.legacy = self.backups / KEY_FILENAME
        self.legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
        self.key_path = self.base / "keys" / KEY_FILENAME
        self.key_path.parent.mkdir()
        self.key_path.write_text(NEW_KEY + "\n", encoding="utf-8")

    def _adopt(self, *, console, previous=""):
        stream = _Console() if console else _Redirected()
        with (
            override_settings(
                BASE_DIR=self.base,
                BACKUP_DIR=str(self.backups),
                FIELD_ENCRYPTION_KEY_FILE="",
                FIELD_ENCRYPTION_KEY_PREVIOUS=previous,
            ),
            patch("sys.stderr", new=stream),
            self.assertLogs("core.encryption_key", level="WARNING") as logs,
        ):
            result = _adopt_legacy_key_file(self.key_path)
        return result, stream.getvalue(), "\n".join(logs.output)

    def test_conflict_prints_the_ready_line_on_a_console(self):
        result, stderr, logs = self._adopt(console=True)
        self.assertEqual(result, self.key_path)
        self.assertIn(f"FIELD_ENCRYPTION_KEY_PREVIOUS={LEGACY_KEY}", stderr)
        # المفتاح نفسه ما يتسربش للوج.
        self.assertNotIn(LEGACY_KEY, logs)

    def test_redirected_output_never_carries_the_key(self):
        _result, stderr, logs = self._adopt(console=False)
        self.assertEqual(stderr, "")
        self.assertNotIn(LEGACY_KEY, logs)
        # اللوج يقول إزاي المشغّل يشوف السطر بدل ما يسيب ساكت.
        self.assertIn("كونسول", logs)

    def test_correct_previous_key_turns_the_warning_into_confirmation(self):
        _result, stderr, logs = self._adopt(console=True, previous=LEGACY_KEY)
        self.assertEqual(stderr, "")
        self.assertIn("الإعداد صح", logs)
        self.assertIn("انقله أو احذفه", logs)
        self.assertNotIn(LEGACY_KEY, logs)
        self.assertNotIn("لم يُحذف أي منهما", logs)

    def test_wrong_previous_key_is_reported_clearly(self):
        _result, stderr, logs = self._adopt(console=True, previous="X" * 44)
        self.assertIn("لا يطابق مفتاح الملف القديم", logs)
        self.assertNotIn("الإعداد صح", logs)
        # السطر الصحيح بيطلع برضه — ده اللي بيصلّح الخطأ.
        self.assertIn(f"FIELD_ENCRYPTION_KEY_PREVIOUS={LEGACY_KEY}", stderr)

    def test_previous_key_from_a_comma_separated_list_counts_as_set(self):
        _result, stderr, logs = self._adopt(console=True, previous=f"{'Y' * 44}, {LEGACY_KEY}")
        self.assertEqual(stderr, "")
        self.assertIn("الإعداد صح", logs)
