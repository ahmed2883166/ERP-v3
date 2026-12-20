"""أمر `restore_company` — استرجاع نسخة شركة.

    python manage.py restore_company --in acme.zip                 # شركة جديدة (الافتراضي الآمن)
    python manage.py restore_company --in acme.zip --target new
    python manage.py restore_company --in acme.zip --target 3 --replace        # يطبع رمز التأكيد
    python manage.py restore_company --in acme.zip --target 3 --replace --confirm AB12CD34

الافتراضي ينشئ شركة جديدة ولا يمس أي شركة قائمة. الاستبدال يحتاج
`--replace` مع رمز التأكيد (يُطبع عند التشغيل بلا رمز)، ويحتاج فوقه
`--force-posted` إن كان في الشركة قيود مرحّلة. الاسترجاع كله في معاملة
واحدة، ويُتحقق بعده من عدد الصفوف وميزان المراجعة.
"""

import json
import sys

from django.core.management.base import BaseCommand, CommandError

from backup.company_restore import (
    CompanyBackupError,
    confirmation_code,
    posted_entries_count,
    restore_company,
)
from backup.management.commands.backup_company import resolve_company


def _read_password(options) -> str:
    """كلمة سر الحزمة المشفرة: من ملف أو المدخل القياسي، وإلا فراغ."""
    path = (options.get("password_file") or "").strip()
    if path:
        try:
            from pathlib import Path as _Path

            text = _Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise CommandError(f"تعذّر قراءة ملف كلمة السر: {exc}") from exc
        return (text.splitlines()[0] if text.splitlines() else "").strip()
    if options.get("password_stdin"):
        return sys.stdin.readline().rstrip("\r\n")
    return ""


class Command(BaseCommand):
    help = "استرجاع نسخة شركة: شركة جديدة افتراضيًا، أو استبدال شركة قائمة برمز تأكيد."

    def add_arguments(self, parser):
        parser.add_argument("--in", dest="path", required=True, help="ملف النسخة (ZIP).")
        parser.add_argument("--target", default="new", help="new (افتراضي) أو معرّف/اسم شركة قائمة.")
        parser.add_argument("--replace", action="store_true", help="استبدال بيانات شركة قائمة (يحتاج --confirm).")
        parser.add_argument("--confirm", default="", help="رمز تأكيد الاستبدال.")
        parser.add_argument("--force-posted", action="store_true", help="السماح بالاستبدال رغم وجود قيود مرحّلة.")
        parser.add_argument("--dry-run", action="store_true", help="فحص الملف بلا أي كتابة.")
        parser.add_argument(
            "--allow-repeat",
            action="store_true",
            help="السماح باسترجاع حزمة استُعيدت على هذا التنصيب من قبل (يكرّر بياناتها).",
        )
        parser.add_argument("--password-file", default="", help="ملف فيه كلمة سر الحزمة المشفرة")
        parser.add_argument(
            "--password-stdin",
            action="store_true",
            help="اقرأ كلمة سر الحزمة من المدخل القياسي (لا تضعها في سطر الأوامر)",
        )

    def handle(self, *args, **options):
        path = options["path"]
        password = _read_password(options)
        password = _read_password(options)
        target = options.get("target") or "new"
        replace = bool(options.get("replace"))
        confirm = (options.get("confirm") or "").strip().upper()
        try:
            if replace:
                company = resolve_company(target)
                if not confirm:
                    code = confirmation_code(path, company.pk, password=password)
                    posted = posted_entries_count(company)
                    self.stdout.write(
                        self.style.WARNING(
                            f"الاستبدال سيمحو بيانات «{company.name}» الحالية"
                            + (f" ({posted} قيدًا مرحّلًا)" if posted else "")
                            + "."
                        )
                    )
                    self.stdout.write(f"للتأكيد أعد التشغيل مع: --replace --confirm {code}")
                    if posted:
                        self.stdout.write("وفيها قيود مرحّلة: أضف --force-posted إن كنت متأكدًا.")
                    return
            report = restore_company(
                path,
                target=target,
                replace=replace,
                confirm=confirm,
                force_posted=bool(options.get("force_posted")),
                dry_run=bool(options.get("dry_run")),
                password=password,
                allow_repeat=bool(options.get("allow_repeat")),
            )
        except CompanyBackupError as exc:
            raise CommandError(str(exc)) from exc
        if report.get("dry_run"):
            self.stdout.write(self.style.SUCCESS("الملف سليم — لم تُكتب أي بيانات."))
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=1))
            return
        self.stdout.write(self.style.SUCCESS(f"تم الاسترجاع إلى الشركة: {report['company']} (#{report['company_id']})"))
        self.stdout.write(f"الجداول: {report['tables']} — الصفوف: {report['rows']} — المرفقات: {report['files']}")
        totals = report["totals"]
        self.stdout.write(
            f"ميزان المراجعة مطابق: مدين {totals['total_debit']} / دائن {totals['total_credit']} "
            f"({totals['accounts']} حسابًا)"
        )
        self.stdout.write("تنبيه: كلمات المرور لا تُنقل — اضبط كلمات مرور المستخدمين المسترجعين.")
