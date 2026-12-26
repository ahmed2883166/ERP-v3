"""قواعد أحمد الثابتة للنسخ الاحتياطي — ٢٦ ديسمبر ٢٠٢٦.

كل تست هنا بيثبت عيبًا كان قائمًا على main قبل الإصلاح:

١) **مجلد النسخ جوه مجلد البرنامج.** حزمة العميل بتسلّم البرنامج في
   مجلد واحد، و`start-admrail.ps1` و`install-backup-scheduler.ps1`
   بيضبطوا `BACKUP_DIR` على `<مجلد البرنامج>\\backups` — والبرنامج نفسه
   افتراضيه `backend/backups`. قاعدة أحمد «إجباري» بتقول العكس: مجلد
   البرنامج بيتبدل عند التحديث أو يتشال عند إعادة التثبيت بعد تلف
   ويندوز، فالنسخ تضيع معاه — وده بالظبط اليوم اللي الباك أب موجود
   عشانه. الباك إند ما كانش بيفحص المكان أصلًا، فالنسخ كانت بتتكتب جوه
   مجلد البرنامج بصمت.

٢) **الوجهة الثانية على درايف البرنامج كانت تحذير بس.** قاعدة أحمد:
   درايف تاني إجباري لو الجهاز فيه أكتر من درايف، والتحذير للجهاز
   اللي فيه درايف واحد بس. التحذير وحده كان بيسمح بالنسختين على نفس
   القرص.

٣) **تجربة الاستعادة كانت بتقف بصمت.** التجربة هي الدليل الوحيد إن
   النسخة بتفتح؛ غيابها أو فشلها أو قدمها ما كانش بيطلع تنبيه ولا
   يظهر كـ«مستحقة» في حالة المجدول — الصمت ده هو اللي بيخلّي نسخًا
   «ناجحة» لشهور تُكتشف يوم الكارثة.
"""

import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from backup import crypto, services


class ClientBackupDirTests(SimpleTestCase):
    """مجلد النسخ في حزمة عميل لازم يكون خارج مجلد البرنامج."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.backend = self.root / "backend"
        self.backend.mkdir()
        self.configured = self.root / "backups"

    def _mark_client(self, marker="VERSION.txt"):
        path = self.root / marker
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("v1", encoding="utf-8")

    def _settings(self, **extra):
        return override_settings(BASE_DIR=self.backend, BACKUP_DIR=str(self.configured), **extra)

    def _cleanup_dir(self, path):
        self.addCleanup(shutil.rmtree, path, True)

    def test_dev_tree_keeps_the_configured_folder(self):
        """شجرة تطوير (بلا علامة حزمة): لا تحويل ولا تغيير سلوك."""
        with self._settings():
            effective, notice = services.backup_dir_target()
        self.assertEqual(effective, self.configured)
        self.assertFalse(notice["moved"])
        self.assertEqual(notice["message"], "")

    def test_client_package_moves_the_folder_out_of_the_program_folder(self):
        """حزمة عميل + مجلد جوه البرنامج = مجلد فعلي بره البرنامج."""
        self._mark_client()
        with self._settings():
            effective, notice = services.backup_dir_target()
        self.assertTrue(notice["moved"])
        self.assertFalse(Path(effective).resolve().is_relative_to(self.root.resolve()))

    def test_client_package_keeps_a_folder_already_outside(self):
        """مجلد مضبوط بره البرنامج يُحترم كما هو."""
        self._mark_client()
        outside = self.root.parent / f"{self.root.name}-elsewhere-backups"
        with override_settings(BASE_DIR=self.backend, BACKUP_DIR=str(outside)):
            effective, notice = services.backup_dir_target()
        self.assertEqual(effective, outside)
        self.assertFalse(notice["moved"])

    def test_system_client_json_marks_a_client_package_too(self):
        """العلامة الجديدة للحزمة `system/client.json` زي `VERSION.txt`."""
        self._mark_client("system/client.json")
        with self._settings():
            _effective, notice = services.backup_dir_target()
        self.assertTrue(notice["moved"])

    def test_backup_dir_writes_outside_and_leaves_the_program_folder_alone(self):
        """النسخ فعلًا: المجلد اللي بيتعمل وينتكتب فيه بره البرنامج."""
        self._mark_client()
        with self._settings():
            folder = services.backup_dir()
        self._cleanup_dir(folder)
        self.assertTrue(folder.is_dir())
        self.assertFalse(folder.resolve().is_relative_to(self.root.resolve()))
        self.assertFalse(self.configured.exists())

    def test_notice_names_both_folders_and_the_setting(self):
        """الملاحظة تقول: كان فين، بقى فين، وازاي المالك يظبطه بنفسه."""
        self._mark_client()
        with self._settings():
            effective, notice = services.backup_dir_target()
        self.assertIn(str(self.configured), notice["message"])
        self.assertIn(str(effective), notice["message"])
        self.assertIn("BACKUP_DIR", notice["message"])
        self.assertIn("مجلد البرنامج", notice["message"])

    def test_alert_reports_the_move(self):
        self._mark_client()
        with self._settings():
            alert = services.backup_dir_alert()
        self.assertEqual(alert["kind"], "backup_dir_inside_program")
        self.assertIn("BACKUP_DIR", alert["detail"])

    def test_no_alert_in_a_dev_tree(self):
        with self._settings():
            self.assertIsNone(services.backup_dir_alert())


class SecondaryDriveRuleTests(SimpleTestCase):
    """الوجهة الثانية: رفض على درايف البرنامج لو فيه درايف تاني، وتحذير لو واحد."""

    PROGRAM = "C:\\ERP-v3\\backend"

    def _problem(self, target, drives):
        with (
            override_settings(BASE_DIR=Path(self.PROGRAM)),
            mock.patch.object(services, "other_drive_letters", return_value=drives),
        ):
            return services.secondary_drive_problem(target)

    def test_refused_on_the_program_drive_when_another_drive_exists(self):
        message = self._problem("C:\\ERP-Backups", ["D"])
        self.assertIn("درايف مختلف", message)
        self.assertIn("D:", message)
        self.assertIn("C:", message)

    def test_warns_only_when_the_machine_has_a_single_drive(self):
        self.assertIsNone(self._problem("C:\\ERP-Backups", []))

    def test_another_drive_is_accepted(self):
        self.assertIsNone(self._problem("D:\\ERP-Backups", ["D"]))

    def test_path_without_a_drive_letter_is_untouched(self):
        self.assertIsNone(self._problem("/var/backups/erp", ["D"]))

    def test_validate_secondary_dir_refuses_before_creating_anything(self):
        """الرفض يقع قبل إنشاء أي مجلد — لا أثر على القرص من مسار مرفوض."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "secondary-root"
            root.mkdir()
            target = root / "same-drive"
            with (
                override_settings(
                    BASE_DIR=Path(self.PROGRAM),
                    BACKUP_SECONDARY_ROOT=str(root),
                    BACKUP_DIR=str(Path(self.PROGRAM) / "backups"),
                ),
                mock.patch.object(services, "other_drive_letters", return_value=["D"]),
                mock.patch.object(services, "secondary_drive_problem", return_value="مرفوض: درايف البرنامج"),
            ):
                with self.assertRaises(services.BackupError):
                    services.validate_secondary_dir(str(target))
            self.assertFalse(target.exists())


class RestoreTrialStateTests(SimpleTestCase):
    """تجربة الاستعادة: غيابها وفشلها وقدمها حالات تُقال، مش صمت."""

    def setUp(self):
        self.now = timezone.now()

    def _last(self, days_ago, ok=True, name="erp-v3-backup.dump"):
        at = self.now - timedelta(days=days_ago)
        return {"at": at.isoformat(), "ok": ok, "file": name}

    def test_never_ran_is_due(self):
        state = services.restore_trial_state(self.now, last={})
        self.assertTrue(state["due"])
        self.assertIsNone(state["last_ok"])
        self.assertIn("تجربة استعادة", state["message"])

    def test_recent_success_is_not_due(self):
        state = services.restore_trial_state(self.now, last=self._last(3))
        self.assertFalse(state["due"])
        self.assertEqual(state["age_days"], 3)
        self.assertEqual(state["message"], "")

    def test_old_success_is_due_again(self):
        state = services.restore_trial_state(self.now, last=self._last(services.RESTORE_TRIAL_MAX_AGE_DAYS + 1))
        self.assertTrue(state["due"])
        self.assertIn(str(services.RESTORE_TRIAL_MAX_AGE_DAYS), state["message"])

    def test_failed_last_trial_is_due_even_when_recent(self):
        state = services.restore_trial_state(self.now, last=self._last(0, ok=False, name="bad.dump"))
        self.assertTrue(state["due"])
        self.assertFalse(state["last_ok"])
        self.assertIn("bad.dump", state["message"])

    def test_alert_severity_follows_the_reason(self):
        failed = services.restore_trial_alert(self.now, last=self._last(0, ok=False))
        self.assertEqual(failed["kind"], "backup_restore_trial_missing")
        self.assertEqual(failed["severity"], "danger")
        old = services.restore_trial_alert(self.now, last=self._last(services.RESTORE_TRIAL_MAX_AGE_DAYS + 5))
        self.assertEqual(old["severity"], "warning")
        self.assertIsNone(services.restore_trial_alert(self.now, last=self._last(1)))


class NewInstallTrialAlertTests(SimpleTestCase):
    """تثبيت جديد لسه ما خدش ولا نسخة: «ما اتعملتش تجربة» معلومة، مش تنبيه.

    كان التنبيه بيطلع من أول يوم على أي تثبيت جديد — ضجيج يعلّم المالك
    يتجاهل التنبيه، فيضيع التنبيه الحقيقي بعد شهور من نسخ بلا تجربة.
    """

    def setUp(self):
        self.now = timezone.now()

    def test_no_alert_before_any_successful_backup(self):
        with mock.patch.object(services, "_has_successful_backup_runs", return_value=False):
            self.assertIsNone(services.restore_trial_alert(self.now, last={}))

    def test_alert_once_backups_run_without_any_trial(self):
        with mock.patch.object(services, "_has_successful_backup_runs", return_value=True):
            alert = services.restore_trial_alert(self.now, last={})
        self.assertEqual(alert["kind"], "backup_restore_trial_missing")
        self.assertEqual(alert["severity"], "warning")
        self.assertIn("تجربة استعادة", alert["detail"])


class KeyCheckSideEffectTests(SimpleTestCase):
    """فحص مكان المفتاح لا يعمل مجلدًا على القرص (دالة قراءة تبقى قراءة)."""

    def test_key_check_lists_the_effective_folder_without_creating_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend").mkdir()
            (root / "VERSION.txt").write_text("v1", encoding="utf-8")
            configured = root / "backups"
            with override_settings(BASE_DIR=root / "backend", BACKUP_DIR=str(configured)):
                dirs = crypto.backup_dirs()
                effective = services.backup_dir_target()[0]
            self.assertIn(Path(effective).resolve(), dirs)
            self.assertFalse(configured.exists(), "فحص المفتاح أنشأ مجلد النسخ المضبوط")
            self.assertFalse(Path(effective).exists(), "فحص المفتاح أنشأ مجلد النسخ الفعلي")
