"""أمر `decrypt_company_export` — فك حزمة شركة مشفرة إلى ZIP عادي.

    python manage.py decrypt_company_export --in acme.zip.enc --out acme.zip --password-stdin

الحزمة المشفرة لا تُفتح بأي أداة ZIP؛ هذا الأمر يفكها بكلمة السر التي أرسلها
المزوّد بقناة منفصلة. التحقق من المصادقة يسبق الفك، فأي تعديل بايت واحد أو
كلمة سر خاطئة يُرفض بلا كتابة أي ملف.
"""

import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from backup import export_crypto


class Command(BaseCommand):
    help = "يفك حزمة شركة مشفرة (ADMRAIL-EXP1) إلى ملف ZIP عادي."

    def add_arguments(self, parser):
        parser.add_argument("--in", dest="path", required=True, help="ملف الحزمة المشفرة (.zip.enc)")
        parser.add_argument("--out", dest="out", default="", help="ملف ZIP الناتج (افتراضيًا بجوار الحزمة)")
        parser.add_argument("--password-file", default="", help="ملف فيه كلمة السر في أول سطر")
        parser.add_argument("--password-stdin", action="store_true", help="اقرأ كلمة السر من المدخل القياسي")

    def handle(self, *args, **options):
        source = Path(options["path"])
        if not source.is_file():
            raise CommandError(f"الملف غير موجود: {source}")
        password = ""
        if options.get("password_file"):
            try:
                text = Path(options["password_file"]).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise CommandError(f"تعذّر قراءة ملف كلمة السر: {exc}") from exc
            password = (text.splitlines()[0] if text.splitlines() else "").strip()
        elif options.get("password_stdin"):
            password = sys.stdin.readline().rstrip("\r\n")
        if not password:
            raise CommandError("كلمة السر مطلوبة: استخدم --password-stdin أو --password-file.")

        out = Path(options.get("out") or source.with_suffix(""))
        try:
            plaintext = export_crypto.decrypt_bytes(source.read_bytes(), password)
        except export_crypto.ExportCryptoError as exc:
            raise CommandError(str(exc)) from exc
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(plaintext)
        self.stdout.write(self.style.SUCCESS(f"فُكّت الحزمة: {out}"))
        self.stdout.write("احذف الملف المفكوك بعد الاسترجاع — فيه بيانات الشركة بلا تشفير.")
