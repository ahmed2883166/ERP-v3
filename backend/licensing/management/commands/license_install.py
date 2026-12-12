"""تثبيت ملف ترخيص بعد التحقق من توقيعه وبصمة هذا الجهاز."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from licensing import guard
from licensing.fingerprint import collect_parts
from licensing.verify import LicenseError, match_fingerprint, verify_document


class Command(BaseCommand):
    help = "ينسخ ملف ترخيص موقّعًا إلى مسار الترخيص بعد التحقق منه."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="مسار ملف الترخيص (.lic) المستلم من المرخِّص.")
        parser.add_argument("--dry-run", action="store_true", help="يتحقق فقط بلا كتابة.")

    def handle(self, *args, **options):
        source = Path(options["file"]).expanduser()
        if not source.is_file():
            raise CommandError(f"الملف غير موجود: {source}")
        try:
            document = json.loads(source.read_text(encoding="utf-8"))
            info = verify_document(document, guard.public_key_b64())
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f"تعذّر قراءة ملف الترخيص: {exc}") from exc
        except LicenseError as exc:
            raise CommandError(str(exc)) from exc

        ok, matched, required = match_fingerprint(info, collect_parts())
        if not ok:
            raise CommandError(
                f"الترخيص صادر لجهاز آخر (تطابق {matched} من {required} أجزاء). "
                "أرسل بصمة هذا الجهاز للمرخِّص: python manage.py license_fingerprint --json"
            )

        target = guard.license_file_path()
        self.stdout.write(f"الترخيص: {info.lic_id or '—'} للعميل: {info.customer or '—'} ينتهي: {info.expires_on}")
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("فحص فقط (dry-run) — لم يُكتب شيء."))
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        guard.status(force=True)
        self.stdout.write(self.style.SUCCESS(f"تم تثبيت الترخيص في {target} — أعد تشغيل الخدمة."))
