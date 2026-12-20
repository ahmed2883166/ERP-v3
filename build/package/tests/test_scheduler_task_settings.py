# -*- coding: utf-8 -*-
"""بند ١٠١: مهمة النسخ المجدولة كانت تُسجَّل بإعدادات افتراضية تفشل بصمت.

المهمة كانت تُسجَّل بلا `Principal`: تعمل فقط والمستخدم مسجّل دخول، وتتوقف
على البطارية، ولا توقظ الجهاز — فنسخة ليلية على لابتوب مقفول أو على
البطارية ما كانت لتعمل أبدًا، ولو عملت تُقطع في منتصفها.

الفحص نصّي على السكربت (نفس نمط `build/package/tests`): pwsh غير متاح في
بيئة التطوير، فالتحقق الحقيقي يحتاج تشغيلًا فعليًا على ويندوز.
"""

import pathlib
import re
import unittest

REPO = pathlib.Path(__file__).resolve().parents[3]
SCHEDULER = REPO / "install-backup-scheduler.ps1"


def scheduler_text():
    return SCHEDULER.read_text(encoding="utf-8-sig")


def register_calls(body):
    """كل نداء `Register-ScheduledTask` بعد ضمّ أسطره الممتدة بالشرطة المائلة."""
    joined = re.sub(r"`\s*\n\s*", " ", body)
    return [line.strip() for line in joined.splitlines() if "Register-ScheduledTask" in line]


class ScheduledTaskSettingsTests(unittest.TestCase):
    def setUp(self):
        self.body = scheduler_text()

    def test_settings_allow_running_on_battery(self):
        """`-AllowStartIfOnBatteries` شرط أساسي: الافتراضي لا يعمل على البطارية."""
        settings = self.body[self.body.index("New-ScheduledTaskSettingsSet") :]
        settings = settings[: settings.index("Register-ScheduledTask")]
        self.assertIn("-AllowStartIfOnBatteries", settings)
        self.assertIn("-DontStopIfGoingOnBatteries", settings)

    def test_settings_do_not_disallow_battery_start(self):
        """الغياب مطلوب أيضًا: `-DisallowStartIfOnBatteries` يلغي السماح."""
        self.assertNotIn("-DisallowStartIfOnBatteries", self.body)
        self.assertNotIn("-StopIfGoingOnBatteries", self.body)

    def test_task_wakes_the_machine(self):
        self.assertIn("-WakeToRun", self.body, "المهمة لا توقظ الجهاز من النوم")

    def test_task_has_a_time_limit(self):
        self.assertIn("-ExecutionTimeLimit", self.body, "مهمة بلا حد زمني تعلّق إلى الأبد")

    def test_task_runs_without_an_interactive_session(self):
        """`Principal` بحساب خدمة: تعمل والمستخدم غير مسجّل دخول."""
        principal = self.body[self.body.index("New-ScheduledTaskPrincipal") :]
        principal = principal[: principal.index("\n\n")] if "\n\n" in principal else principal
        self.assertIn("-LogonType ServiceAccount", principal)
        self.assertIn("-UserId \"SYSTEM\"", principal)

    def test_task_runs_at_highest_privilege(self):
        self.assertIn("-RunLevel Highest", self.body)
        self.assertNotIn("-RunLevel Limited", self.body)
        self.assertNotIn("-RunLevel Lowest", self.body)

    def test_every_registration_uses_the_principal(self):
        """الغياب الأخطر: إعدادات سليمة ثم `Register` بلا `-Principal`."""
        calls = register_calls(self.body)
        self.assertTrue(calls, "لم يُعثر على نداء Register-ScheduledTask")
        for call in calls:
            self.assertIn("-Principal", call, f"نداء تسجيل بلا Principal: {call}")
            self.assertIn("-Settings", call, f"نداء تسجيل بلا Settings: {call}")


if __name__ == "__main__":
    unittest.main()
