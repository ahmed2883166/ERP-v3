"""فحص قوة كلمة سر بنفس قواعد شاشة الويب — بلا تكرار للقواعد في PowerShell.

يستخدمه مثبّت الحزمة قبل إنشاء حساب المدير: شاشة الويب ترفض كلمة سر ضعيفة،
والمثبّت كان يقبلها لأن `createsuperuser --noinput` لا يفحص القوة.

الاستخدام:
    echo "كلمة السر" | erp-backend check_password
    erp-backend check_password --from-file path.txt

الخرج: "OK" ورمز 0 عند القبول، ونص الرفض العربي ورمز 1 عند الرفض، ورمز 2 إذا
لم يصل شيء على المدخل. كلمة السر تُقرأ من المدخل لا من سطر الأوامر، فلا تظهر
في قائمة العمليات ولا في سجل الأوامر.
"""

import sys
from pathlib import Path

from django.core.management.base import BaseCommand

from core.password_policy import password_refusal


class Command(BaseCommand):
    help = "يفحص كلمة سر من المدخل القياسي بقواعد الواجهة نفسها (0 مقبولة، 1 مرفوضة)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-file",
            default="",
            help="ملف فيه كلمة السر في أول سطر (بديل المدخل القياسي)",
        )

    def handle(self, *args, **options):
        path = (options.get("from_file") or "").strip()
        if path:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                self.stderr.write(f"تعذّر قراءة ملف كلمة السر: {exc}")
                raise SystemExit(2) from exc
            password = text.splitlines()[0] if text.splitlines() else ""
        else:
            password = sys.stdin.readline()

        password = password.rstrip("\r\n")
        if not password:
            self.stderr.write("لم تصل كلمة سر على المدخل.")
            raise SystemExit(2)

        refusal = password_refusal(password)
        if refusal:
            self.stdout.write(refusal)
            raise SystemExit(1)
        self.stdout.write("OK")
