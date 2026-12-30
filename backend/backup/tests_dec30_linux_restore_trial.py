"""تجربة الاستعادة المجدولة على لينكس (قرار ٣٠/١٢/٢٠٢٦).

مهام ويندوز فيها «ERP-v3 Restore Trial» أسبوعيًا (الأحد ٤:٠٠ ص)، وسكربت
لينكس كان يسجّل ثلاث مهام فقط — فتنصيب لينكس ما كانتش بتتجرّب استعادته
أبدًا، والتنبيه `backup_restore_trial_missing` يظهر في اللوحة ولا شيء
يشغّل التجربة. هذه الاختبارات تثبت أن السكربت يسجّل المهمة الرابعة بنفس
الجدول، اختيارية (حزمة قديمة بلا الأمر لا تفشل تثبيتها)، وضمن فحص --check.
"""

from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parent.parent.parent / "install-backup-scheduler.sh"


class LinuxRestoreTrialTests(SimpleTestCase):
    def setUp(self):
        self.text = SCRIPT.read_text(encoding="utf-8")

    def test_restore_trial_line_exists_with_weekly_schedule(self):
        lines = [
            line for line in self.text.splitlines() if "restore_trial" in line and line.startswith("LINE_RESTORE=")
        ]
        self.assertEqual(len(lines), 1, "سطر cron واحد لتجربة الاستعادة")
        line = lines[0]
        # الأحد (0) الساعة 4:00 — نفس جدول مهمة ويندوز.
        self.assertIn('"0 4 * * 0 ', line)
        self.assertIn("manage.py restore_trial", line)
        self.assertIn("# erp-v3-restore-trial", line)
        self.assertIn("erp-v3-restore-trial.log", line)

    def test_task_is_registered_in_the_arrays(self):
        self.assertIn("erp-v3-restore-trial", self.text)
        self.assertIn("restore_trial)", self.text)
        self.assertIn('"تجربة الاستعادة"', self.text)
        self.assertIn('"$LINE_RESTORE"', self.text)

    def test_restore_trial_is_optional(self):
        # حزمة قديمة بلا أمر restore_trial: التثبيت ينجح والمهمة تُتخطى.
        required = [line for line in self.text.splitlines() if line.startswith("REQUIRED=")]
        self.assertEqual(required, ["REQUIRED=(1 1 0 0)"])

    def test_install_and_check_loops_cover_all_four(self):
        self.assertEqual(self.text.count("for i in 0 1 2 3; do"), 2, "حلقة التثبيت وحلقة --check لازم تغطي الأربع مهام")
        self.assertNotIn("for i in 0 1 2; do", self.text)
