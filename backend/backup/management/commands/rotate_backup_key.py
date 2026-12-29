"""أمر إداري: تدوير مفتاح تشفير النسخ الاحتياطي.

    python manage.py rotate_backup_key
    python manage.py rotate_backup_key --status     # حالة التدوير فقط
    python manage.py rotate_backup_key --limit 2    # تجربة على نسختين

يعيد تشفير كل نسخة قديمة بالمفتاح الجديد (فك بالقديم ← تشفير بالجديد ←
تحقق ← استبدال ذري)، ويكمل من حيث توقف لو انقطع، ولا يمسح المفتاح القديم
من الاستخدام قبل أن تُفك كل النسخ بالجديد. تقرير كامل يُطبع ويُحفظ ملفًا.
"""

from django.core.management.base import BaseCommand, CommandError

from backup import rotation


class Command(BaseCommand):
    help = "تدوير مفتاح تشفير النسخ الاحتياطية وإعادة تشفير النسخ القديمة."

    def add_arguments(self, parser):
        parser.add_argument("--status", action="store_true", help="عرض حالة التدوير فقط بلا أي تغيير.")
        parser.add_argument("--limit", type=int, default=None, help="معالجة أول N نسخة فقط (تجربة).")

    def handle(self, *args, **options):
        if options["status"]:
            state = rotation.read_state()
            if not state:
                self.stdout.write("لا يوجد تدوير جارٍ — المفتاح الحالي هو المستخدم لكل النسخ الجديدة.")
                return
            files = state.get("files") or {}
            done = sum(1 for record in files.values() if record.get("status") == "ok")
            failed = sum(1 for record in files.values() if record.get("status") == "failed")
            self.stdout.write(
                f"تدوير قائم: الحالة {state.get('phase')}، بدأ {state.get('started_at')}، "
                f"نجح {done}، فشل {failed} من {len(files)} ملفًا مسجّلًا."
            )
            return
        try:
            report = rotation.rotate(limit=options.get("limit"))
        except rotation.RotationError as exc:
            raise CommandError(str(exc))
        self.stdout.write(
            f"تدوير المفتاح: نجح {report['rotated']}، تُخطي {report['skipped']}، فشل {report['failed']} "
            f"من {report['total']} نسخة — {report['seconds']} ثانية."
        )
        for record in report["files"]:
            if record.get("status") == "failed":
                self.stdout.write(self.style.ERROR(f"FAILED: {record.get('path')} — {record.get('error')}"))
        for line in report["instructions"]:
            self.stdout.write(line)
        if report["failed"]:
            raise CommandError(
                f"لم يكتمل التدوير: {report['failed']} نسخة لم تُعد تشفيرها (لم تُمسّ). "
                "المفتاح القديم ما زال مقبولًا — أصلح السبب وأعد التشغيل."
            )
        if report.get("phase") != rotation.PHASE_DONE:
            # «اكتمل» يعني أن المفتاح الجديد هو المستخدم فعلًا. البيئة لم
            # تُحدَّث بعد، فالرسالة السابقة كانت تقول «اكتمل» والبرنامج
            # ما زال يشفّر بالمفتاح القديم.
            self.stdout.write(
                self.style.WARNING(
                    "الملفات كلها أُعيد تشفيرها، لكن المفتاح الجديد لم يصبح مستخدمًا بعد: "
                    "BACKUP_ENCRYPTION_KEY في البيئة ما زال القديم. أكمل الخطوة المكتوبة أدناه "
                    "(وإلا بقي ملف الحالة مفتوحًا ولم يعمل تدوير تالٍ)."
                )
            )
            return
        self.stdout.write(self.style.SUCCESS("اكتمل التدوير: كل النسخ مشفرة بالمفتاح الجديد."))
