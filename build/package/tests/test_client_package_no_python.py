# -*- coding: utf-8 -*-
"""حزمة العميل على جهاز بلا Python: كل أمر على erp-backend.exe.

العطل (بند ٨٩ و٩٠ في تقرير المطابقة): جهاز العميل عنده ويندوز وبس، بلا Python
وبلا `backend\\manage.py` (كل ملفات `.py` محظورة في الحزمة). ومع ذلك:

  * `install-admrail.ps1` كان يرفض التثبيت لو مفيش Python، ولو اتنصب Python كان
    بيفشل عند `manage.py` الغائب.
  * `install-backup-scheduler.ps1` كان بيدوّر على `.venv\\Scripts\\python.exe`
    و`manage.py`، وكان بيتأكد من وجود الأمر بملف `.py` جوه `commands/` — وهو
    غير موجود في حزمة مترجمة. وكان السكربت نفسه خارج الحزمة أصلًا.

الفحوص دي تقفل الأبواب دي: مفيش شرط Python، كل نداء بيمشي على المشغّل
(erp-backend.exe) مع Python كبديل مطوّر، والسكربت داخل الحزمة.
"""

import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
TEMPLATES = HERE / "templates"
INSTALLER = TEMPLATES / "install-admrail.ps1"
SCHEDULER = REPO / "install-backup-scheduler.ps1"

sys.path.insert(0, str(HERE))

import verify_package  # noqa: E402


def read(path: pathlib.Path) -> str:
    return path.read_bytes().decode("utf-8-sig")


class InstallerNeedsNoPythonTests(unittest.TestCase):
    def test_installer_does_not_refuse_a_machine_without_python(self):
        body = read(INSTALLER)
        self.assertNotIn("مفيش Python", body, "التثبيت النظيف لازم يعدّي بلا Python")
        self.assertNotIn("ثبّت Python 3.12", body)

    def test_installer_fails_only_when_the_runner_is_missing_too(self):
        body = read(INSTALLER)
        self.assertIn("مفيش erp-backend.exe في مجلد backend", body)
        # الرسالة عربية صريحة، لا استثناء خام
        self.assertIn("الحزمة ناقصة", body)

    def test_every_command_call_goes_through_the_runner(self):
        body = read(INSTALLER)
        self.assertNotIn("Invoke-Python $python", body, "نداء قديم على Python وحده")
        self.assertNotIn("@($manage,", body, "نداء قديم على manage.py")
        self.assertIn('$runnerExe = if ($script:AppExe) { $script:AppExe } else { $script:Python }', body)
        for command in ("migrate", "backup_now", "create_company_admin", "shell"):
            with self.subTest(command=command):
                self.assertIn('"%s"' % command, body)
        self.assertIn("$runnerArgs + @(", body)
        # أسماء المتغيّرات غير حساسة لحالة الحرف في PowerShell: $appExe هو نفسه
        # $script:AppExe، وسطر التجميع كان بيكتب فوق مسار الـexe ويكسر مسار Python.
        self.assertNotIn("$appExe", body)
        self.assertNotIn("$appArgs", body)

    def test_installer_prefers_the_compiled_exe(self):
        body = read(INSTALLER)
        self.assertIn('Join-Path $AppRoot "backend\\erp-backend.exe"', body)
        self.assertIn("$script:AppExe", body)


class SchedulerNeedsNoPythonTests(unittest.TestCase):
    def test_scheduler_resolves_the_exe_before_python(self):
        body = read(SCHEDULER)
        self.assertIn("function Resolve-ErpCommandRunner", body)
        exe_index = body.index('"erp-backend.exe"')
        python_index = body.index(".venv\\Scripts\\python.exe")
        self.assertLess(exe_index, python_index, "الـexe يُجرَّب قبل Python")

    def test_command_probe_asks_the_runner_not_a_py_file(self):
        body = read(SCHEDULER)
        self.assertIn('Invoke-Runner -Arguments @("help", $Command)', body)
        self.assertNotIn("management[\\\\/]commands", body, "فحص ملف .py غير موجود في الحزمة المترجمة")

    def test_registered_task_runs_through_the_runner(self):
        body = read(SCHEDULER)
        self.assertNotIn("New-ScheduledTaskAction -Execute $python", body)
        self.assertIn("-RunCommand ", body)
        # المهمة بتستدعي السكربت نفسه، فيضبط بيئة الحزمة ثم يشغّل exe
        self.assertIn("-File \"' + $scriptPath + '\" -RunCommand ' + $spec.Command", body)

    def test_task_run_mode_sets_the_package_environment(self):
        body = read(SCHEDULER)
        for key in ("ENV_FILE", "ERP_MEDIA_ROOT"):
            with self.subTest(key=key):
                self.assertIn('"%s"' % key, body)

    def test_scheduler_does_not_pin_the_backup_folder_inside_the_package(self):
        """BACKUP_DIR مش مسار حزمة: قيمته من .env أو يختارها الباك إند بره مجلد البرنامج.

        كان `@{ Key = "BACKUP_DIR"; Path = "backups" }` بيضبطه على
        <جذر الحزمة>\\backups — جوه مجلد البرنامج، وبيتغلب على .env،
        فالنسخ المجدولة تضيع مع التحديث أو إعادة التثبيت.
        """
        body = read(SCHEDULER)
        self.assertNotIn('@{ Key = "BACKUP_DIR"', body)
        self.assertNotIn("Join-Path $Root 'backups'", body)

    def test_launcher_does_not_pin_the_backup_folder_inside_the_package(self):
        body = read(TEMPLATES / "start-admrail.ps1")
        self.assertNotIn("$env:BACKUP_DIR = Join-Path $Root 'backups'", body)
        self.assertNotIn("$env:BACKUP_DIR", body)

    def test_scheduler_reports_in_arabic_instead_of_throwing(self):
        body = read(SCHEDULER)
        self.assertIn("مفيش erp-backend.exe في مجلد backend ولا Python", body)
        self.assertIn("تعذّر تشغيل", body)

    def test_scheduler_is_utf8_with_bom(self):
        self.assertTrue(SCHEDULER.read_bytes().startswith(b"\xef\xbb\xbf"))


class SchedulerShipsTests(unittest.TestCase):
    def test_builder_copies_the_scheduler_into_the_package(self):
        source = (HERE / "package_client.py").read_text(encoding="utf-8")
        self.assertIn('ROOT_LAUNCHER_FILES = ("install-backup-scheduler.ps1",)', source)

    def test_package_without_the_scheduler_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = "backend/erp-backend.exe"
            launcher = "start-admrail.ps1"
            for name in (
                exe,
                "frontend/dist/index.html",
                "README-AR.txt",
                "VERSION.txt",
                "Start-Admrail.cmd",
                launcher,
                "Install-Admrail.cmd",
                "install-admrail.ps1",
                "Check-Package.cmd",
                "Check-Package.ps1",
                verify_package.FINGERPRINT_NAME,
                "Uninstall-Admrail.cmd",
                "uninstall-admrail.ps1",
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            for folder in ("license", "backups"):
                (root / folder).mkdir(parents=True, exist_ok=True)
            problems = verify_package.check_structure(root)
            self.assertTrue(
                any("install-backup-scheduler.ps1" in problem for problem in problems),
                problems,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
