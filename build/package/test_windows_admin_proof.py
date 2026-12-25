# -*- coding: utf-8 -*-
"""فحوص ثابتة لدليل حساب المدير في رن ويندوز: المسار، والخطوة، وصرامة الإثبات.

الرن 50374644162 عدّى «بنجاح» وهو أعمى في نقطة المدير: الملف اللي فيه اسم
وكلمة سر المدير كان بيتكتب في مكان المثبّت ما بيقراهوش، ومفيش خطوة بتثبت أن
الحساب اتعمل ولا إن الدخول بيه بينجح. والرن 50392701815 فشل في خطوة الإثبات
لأن السيرفر اللي اتفتح في خطوة اتقفل مع نهايتها. والمراجعة كشفت إن تشغيل
السكربت عبر stdin على ويندوز REPL بيكمل بعد الاستثناء، فيقدر يطبع CHECK:OK
وكود الخروج 0 والحساب غلط. الفحوص دي بتقفل الأبواب دي كلها:

  * install-answer.ini يُكتب في جذر البرنامج (AppRoot) اللي المثبّت بيقرأ منه،
    ومُستثنى من git، وبيتحذف بعد نجاح الإنشاء لأنه فيه كلمة سر.
  * التثبيت والتشغيل والإثبات في خطوة واحدة، والسيرفر بيتوقف في finally.
  * فحص «البرنامج شغال» بيطلب 200 من مسار حقيقي، مش أي رد (404 على /).
  * سكربتات الفحص بتتشغّل بـshell -c مع exec، فالاستثناء بيفشل الخطوة.
  * الإثبات بيطلب رمز جلسة فعلي، بيرفض تحدي MFA، بيتأكد إن الرمز مقبول في
    /api/auth/me/، وإن كلمة سر غلط تترفض 400/401.
  * الحساب مدير شركة مربوط بشركته، والشركة لها دليل حسابات وموديولات مفعّلة.
  * المثبّت بيفشل لو مفيش كلمة سر على جهاز فاضي، ومش بيسيب الملف على القرص.
  * لا وثيقة ترشد العميل إلى createsuperuser.
"""

import pathlib
import re
import unittest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "windows-install-verify.yml"
CHECK = REPO / ".github" / "ci" / "check_company_admin.py"
INSTALLER = REPO / "build" / "package" / "templates" / "install-admrail.ps1"
ANSWER = REPO / "build" / "package" / "templates" / "install-answer.ini.example"
README = REPO / "build" / "package" / "templates" / "README-AR.txt"
VERIFY = REPO / "build" / "package" / "verify_package.py"
COMMAND = REPO / "backend" / "core" / "management" / "commands" / "create_company_admin.py"
GITIGNORE = REPO / ".gitignore"


def read(path):
    return path.read_bytes().decode("utf-8-sig")


def steps():
    """يقسّم الـworkflow إلى خطوات: [(الاسم, نص الخطوة)]."""
    body = read(WORKFLOW)
    parts = re.split(r"^      - name: (.+)$", body, flags=re.M)
    return [(parts[i].strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def step_named(fragment):
    for name, body in steps():
        if fragment in name:
            return name, body
    raise AssertionError("خطوة غير موجودة: %s" % fragment)


class AnswerFileTests(unittest.TestCase):
    def test_answers_are_written_where_the_installer_reads_them(self):
        wf = read(WORKFLOW)
        installer = read(INSTALLER)
        self.assertIn('$iniPath = Join-Path $AppRoot "install-answer.ini"', installer)
        self.assertIn("Out-File -FilePath install-answer.ini", wf)
        self.assertNotIn("build/package/templates/install-answer.ini", wf)

    def test_installer_receives_the_admin_answers(self):
        wf = read(WORKFLOW)
        self.assertIn('-AdminUsername "verify_owner"', wf)
        self.assertIn("-AdminPassword $env:ERP_ADMIN_PASSWORD", wf)
        self.assertIn('-CompanyName "Verification Company"', wf)

    def test_answer_file_is_never_committed(self):
        self.assertIn("install-answer.ini", read(GITIGNORE).split("\n"))

    def test_answer_file_holds_the_company_and_the_admin(self):
        body = read(ANSWER)
        for key in ("DatabaseUrl=", "CompanyName=", "AdminUsername=", "AdminPassword="):
            with self.subTest(key=key):
                self.assertIn(key, body)

    def test_cleanup_runs_even_when_the_proof_fails(self):
        name, body = step_named("Remove the silent answers")
        self.assertIn("if: always()", body)
        self.assertIn("Remove-Item install-answer.ini -Force", body)


class SingleStepTests(unittest.TestCase):
    def test_start_and_proof_live_in_one_step(self):
        name, body = step_named("Start the app")
        self.assertIn("Start-Process", body)
        self.assertIn("/api/auth/login/", body)
        self.assertIn("Stop-Process", body)

    def test_no_other_step_starts_the_server(self):
        for name, body in steps():
            if "Start the app" in name:
                continue
            self.assertNotIn("runserver", body, "خطوة تانية بتشغّل السيرفر: %s" % name)

    def test_server_is_stopped_in_a_finally(self):
        name, body = step_named("Start the app")
        tail = body[body.index("finally {") :]
        self.assertIn("Stop-Process", tail)
        self.assertIn("HasExited", tail)

    def test_app_probe_requires_200_on_a_real_endpoint(self):
        name, body = step_named("Start the app")
        self.assertIn("/api/auth/csrf/", body)
        self.assertIn("-eq 200", body)
        self.assertNotIn("-gt 0)", body)
        self.assertNotIn("a response counts as up", body)


class ProofStepTests(unittest.TestCase):
    def test_scripts_run_through_exec_not_stdin(self):
        wf = read(WORKFLOW)
        self.assertNotIn("| python manage.py shell", wf)
        self.assertIn("manage.py shell -c", wf)
        self.assertIn("exec(compile(open(r'$check'", wf)
        self.assertIn("exec(compile(open(r'$seed'", wf)

    def test_proof_requires_a_real_session_token(self):
        _, body = step_named("Start the app")
        self.assertIn("if (-not $resp.token)", body)
        self.assertIn("الدخول نجح بحساب المدير وأعاد رمز جلسة", body)

    def test_proof_refuses_an_mfa_challenge(self):
        _, body = step_named("Start the app")
        self.assertIn("if ($resp.mfa_enrollment_required -or $resp.mfa_required)", body)
        branch = body.split("if ($resp.mfa_enrollment_required -or $resp.mfa_required)")[1]
        self.assertIn("exit 1", branch.split("}")[0])

    def test_proof_uses_the_token(self):
        _, body = step_named("Start the app")
        self.assertIn("/api/auth/me/", body)
        self.assertIn('Authorization = "Token $($resp.token)"', body)

    def test_proof_checks_the_account_in_the_database(self):
        _, body = step_named("Start the app")
        self.assertIn("check_company_admin.py", body)
        self.assertIn("CHECK:OK", body)
        script = read(CHECK)
        for fragment in ("is_superuser", "Company", "ChartOfAccount", "CompanyModule", "raise SystemExit(1)"):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, script)

    def test_proof_rejects_a_wrong_password(self):
        _, body = step_named("Start the app")
        self.assertIn("$status -ne 400 -and $status -ne 401", body)


class InstallerTests(unittest.TestCase):
    def test_default_install_creates_a_company_admin(self):
        body = read(INSTALLER)
        self.assertIn("create_company_admin", body)
        self.assertNotIn("createsuperuser", body)
        self.assertIn("--company-name", body)

    def test_missing_password_on_a_fresh_device_fails_loudly(self):
        body = read(INSTALLER)
        self.assertIn("مفيش كلمة سر مدير", body)
        block = body[body.index("مفيش كلمة سر مدير") - 200 :]
        self.assertIn("Fail", block.split("مفيش كلمة سر مدير")[0])

    def test_placeholder_password_is_refused(self):
        self.assertIn("CHANGE_ME", read(INSTALLER))

    def test_answer_file_is_deleted_after_a_successful_install(self):
        body = read(INSTALLER)
        self.assertIn("Remove-Item -LiteralPath $iniPath -Force", body)
        self.assertIn("احفظ كلمة السر في مكان آمن", body)

    def test_installer_keeps_its_bom(self):
        self.assertTrue(INSTALLER.read_bytes().startswith(b"\xef\xbb\xbf"))


class RootEncodingFixTests(unittest.TestCase):
    """الإصلاح في الجذر: manage.py ونقطة دخول النسخة المترجمة، لا في أمر واحد."""

    def test_manage_py_reconfigures_before_any_command(self):
        body = (REPO / "backend" / "manage.py").read_text(encoding="utf-8")
        self.assertIn('reconfigure(errors="replace")', body)
        # الاستدعاء نفسه، لا سطر التعريف: "def _reconfigure_streams()" بيسبق
        # execute_from_command_line دايمًا، فالفحص عليه كان بيمرّ حتى لو الاستدعاء
        # اتشال. المسافة البادئة أربع مسافات جوه main.
        self.assertIn("\n    _reconfigure_streams()", body)
        self.assertLess(
            body.index("\n    _reconfigure_streams()"),
            body.index("execute_from_command_line"),
        )
        self.assertIn("AttributeError", body)
        self.assertIn("ValueError", body)

    def test_packaged_entry_point_reconfigures_too(self):
        body = (REPO / "build" / "nuitka" / "erp_entry.py").read_text(encoding="utf-8")
        self.assertIn('reconfigure(errors="replace")', body)
        main = body[body.index("def main():") :]
        self.assertIn("_reconfigure_streams()", main)

    def test_every_python_call_in_the_installer_goes_through_the_wrapper(self):
        body = read(INSTALLER)
        self.assertNotIn("& $python", body)
        self.assertIn("function Invoke-Python", body)
        self.assertIn("$ErrorActionPreference = $previous", body)
        # كل نداء بيمشي على مشغّل الأوامر: erp-backend.exe في حزمة العميل،
        # وPython + manage.py بديل مطوّر فقط (بند ٩٠).
        self.assertGreaterEqual(body.count("Invoke-Python $runnerExe"), 5)
        # نسخة احتياطية قبل التحديث: مسار العميل اللي عنده تثبيت قائم
        self.assertIn('"backup_now"', body)


class DocsTests(unittest.TestCase):
    def test_readme_does_not_send_the_customer_to_createsuperuser(self):
        body = read(README)
        self.assertNotIn("createsuperuser", body)
        self.assertIn("create_company_admin", body)


class PackageCheckTests(unittest.TestCase):
    def test_package_check_proves_the_command_shipped(self):
        body = read(VERIFY)
        self.assertNotIn("createsuperuser", body)
        self.assertIn('"create_company_admin", "--help"', body)

    def test_package_smoke_login_refuses_an_mfa_challenge(self):
        body = read(VERIFY)
        self.assertIn("mfa_challenge", body)
        self.assertIn("entered = login_ok and not mfa_challenge", body)


class CommandTests(unittest.TestCase):
    def test_command_exists_and_creates_a_company_admin(self):
        self.assertTrue(COMMAND.is_file(), "أمر create_company_admin مفقود")
        body = read(COMMAND)
        self.assertIn("is_superuser=False", body)
        self.assertIn("role=User.Role.ADMIN", body)

    def test_command_uses_the_setup_services(self):
        body = read(COMMAND)
        for call in (
            "create_company_with_setup",
            "seed_default_chart",
            "activate_core_modules",
            "activate_activity",
            "seed_default_roles",
            "assign_role",
            "seed_company_hr_defaults",
            "log_action",
        ):
            with self.subTest(call=call):
                self.assertIn(call, body, "خطوة مفقودة من مسار الإعداد: %s" % call)

    def test_password_comes_from_stdin_not_argv(self):
        body = read(COMMAND)
        self.assertIn("sys.stdin.readline()", body)
        self.assertIn("validate_password(password, user=candidate)", body)
        self.assertNotIn("--admin-password ", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
