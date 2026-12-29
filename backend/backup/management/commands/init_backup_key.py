"""تجهيز مفتاح تشفير النسخ الاحتياطية في تثبيت جديد.

التثبيت النظيف كان بلا مسار يجهّز BACKUP_ENCRYPTION_KEY: غيابه يوقف
أول نسخة (لا تُكتب نسخة غير مشفرة أبدًا)، فيبقى العميل بلا نسخ احتياطي
حتى يتصل بالمورّد. هذا الأمر (أو دالة crypto.ensure_backup_key التي
يناديها) يجهّز المفتاح مرة واحدة ويحفظه بصلاحية 0600 ويسجّل مساره في
.env — ولا يطبع المفتاح نفسه.
"""

from django.core.management.base import BaseCommand

from backup import crypto


class Command(BaseCommand):
    help = "يجهّز مفتاح تشفير النسخ الاحتياطية إن لم يكن موجودًا (لا يطبع المفتاح)."

    def add_arguments(self, parser):
        parser.add_argument("--path", default="", help="مسار ملف المفتاح (افتراضي: backups/backup_encryption.key).")
        parser.add_argument("--env-file", default="", help="مسار .env لتسجيل مسار المفتاح فيه.")
        parser.add_argument(
            "--force-new",
            action="store_true",
            help="اقبل توليد مفتاح جديد رغم أن الملف المضبوط مفقود (النسخ القديمة لن تُستعاد).",
        )

    def handle(self, *args, **options):
        path = options["path"] or None
        env_file = options["env_file"] or None
        try:
            _text, created = crypto.ensure_backup_key(
                path=path, env_path=env_file, force_new=bool(options["force_new"])
            )
        except crypto.BackupCryptoError as exc:
            self.stderr.write(f"تعذّر تجهيز المفتاح: {exc}")
            raise SystemExit(1) from exc
        target = path or crypto.key_file_path()
        if created:
            self.stdout.write(
                f"أُنشئ مفتاح نسخ جديد في {target} — احتفظ به مع النسخ الاحتياطية: بدونه لا تُستعاد أي نسخة."
            )
        else:
            self.stdout.write(f"مفتاح النسخ موجود وصالح في {target}.")
