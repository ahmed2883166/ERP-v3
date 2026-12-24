"""ACL مجلد النسخ على ويندوز (بند ٢٥/١٢/٢٠٢٦).

الفرع السابق في `_harden_private_path` كان يتوقف على ويندوز بلا أي بديل،
فورقة النسخة وبصمتها وملف مفتاح الحقول ترث ACL المجلد الأب. هذه الاختبارات
تثبّت الفرعين: chmod على POSIX، وicacls على ويندوز، وأن فشل icacls تحذير
لا يُفشل النسخة.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from backup import services


def _fake_windows_root(tmp):
    """SystemRoot وهمي فيه System32/icacls.exe حتى يمر فحص الوجود على لينكس."""
    root = Path(tmp) / "Windows"
    (root / "System32").mkdir(parents=True, exist_ok=True)
    (root / "System32" / "icacls.exe").write_bytes(b"")
    return root


def _run_result(returncode=0, stdout="", stderr=""):
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


class WindowsBackupAclTests(SimpleTestCase):
    def test_posix_still_uses_chmod(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "backup.dump"
            target.write_bytes(b"x")
            with (
                patch.object(services, "_IS_POSIX", True),
                patch.object(services, "_IS_WINDOWS", False),
                patch.object(services.os, "chmod") as chmod,
            ):
                services._harden_private_path(target, 0o600)
            chmod.assert_called_once_with(target, 0o600)

    def test_windows_directory_gets_inherited_acl(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            # icacls.exe وهمي داخل SystemRoot مؤقت: على لينكس لا يوجد
            # C:\Windows، والفرع كان يرجع قبل نداء icacls فيقع التست.
            fake_root = _fake_windows_root(tmp)
            with (
                patch.object(services, "_IS_POSIX", False),
                patch.object(services, "_IS_WINDOWS", True),
                patch.dict(services.os.environ, {"SystemRoot": str(fake_root)}),
                patch.object(services.subprocess, "run", return_value=_run_result()) as run,
            ):
                services._harden_private_path(directory, 0o700)
            args = run.call_args[0][0]
            self.assertEqual(args[1], str(directory))
            self.assertIn("/inheritance:r", args)
            self.assertIn("/grant:r", args)
            self.assertIn("SYSTEM:(OI)(CI)F", args)
            self.assertIn("*S-1-5-32-544:(OI)(CI)F", args)
            # المالك بالـSID: لا اسم حساب ولا لغة ويندوز تفرق.
            self.assertIn("*S-1-3-4:(OI)(CI)F", args)
            # المنح قبل قطع الوراثة: فشل قطع الوراثة يترك ACL أوسع، أما فشل
            # المنح بعد القطع فيترك الملف بلا وصول ويحتاج أخذ ملكية.
            self.assertLess(args.index("/grant:r"), args.index("/inheritance:r"))
            self.assertFalse(run.call_args[1].get("shell", False))

    def test_windows_file_gets_plain_acl(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "backup.dump"
            target.write_bytes(b"x")
            fake_root = _fake_windows_root(tmp)
            with (
                patch.object(services, "_IS_POSIX", False),
                patch.object(services, "_IS_WINDOWS", True),
                patch.dict(services.os.environ, {"SystemRoot": str(fake_root)}),
                patch.object(services.subprocess, "run", return_value=_run_result()) as run,
            ):
                services._harden_private_path(target, 0o600)
            args = run.call_args[0][0]
            self.assertIn("SYSTEM:(F)", args)
            self.assertIn("*S-1-3-4:(F)", args)
            self.assertNotIn("SYSTEM:(OI)(CI)F", args)

    def test_windows_icacls_failure_only_warns(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(services, "_IS_POSIX", False),
            patch.object(services, "_IS_WINDOWS", True),
            patch.dict(services.os.environ, {"SystemRoot": str(_fake_windows_root(tmp))}),
            patch.object(services.subprocess, "run", return_value=_run_result(returncode=5, stderr="denied")),
        ):
            with self.assertLogs("backup.services", level="WARNING"):
                services._harden_private_path(Path(tmp), 0o700)

    def test_windows_without_icacls_does_nothing(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(services, "_IS_POSIX", False),
            patch.object(services, "_IS_WINDOWS", True),
            patch.dict(services.os.environ, {"SystemRoot": str(Path(tmp) / "no-windows-here")}),
            patch.object(services.subprocess, "run") as run,
        ):
            services._harden_private_path(Path(tmp), 0o700)
        run.assert_not_called()
