"""فحص ترخيص حزمة العميل قبل تشغيل البرنامج.

يستدعيه ملف التشغيل في الحزمة (Start-Admrail.cmd على ويندوز وstart-erp.sh على
لينكس) أول شيء: لا `migrate` ولا خادم قبل ترخيص سليم. الرسائل عربية لأنها
تُعرض في نافذة التشغيل أمام العميل، وكود الخروج غير الصفري هو ما يوقف التشغيل.

    erp-backend license_check                     # license/license.json أو ERP_LICENSE_FILE
    erp-backend license_check --file D:\\x\\license.json --machine <id>
"""

import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core import licensing


class Command(BaseCommand):
    help = "التحقق من ملف ترخيص العميل: التوقيع وتاريخ الانتهاء وارتباط الجهاز."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default="",
            help="مسار ملف الترخيص (افتراضيًا ERP_LICENSE_FILE ثم license/license.json).",
        )
        parser.add_argument(
            "--machine",
            default="",
            help="معرّف الجهاز (افتراضيًا ERP_MACHINE_ID) — يُقارن فقط إن كان الترخيص مرتبطًا بجهاز.",
        )
        parser.add_argument("--quiet", action="store_true", help="لا تطبع شيئًا عند نجاح الفحص.")

    def handle(self, *args, **options):
        raw_path = (options["file"] or os.environ.get("ERP_LICENSE_FILE") or "license/license.json").strip()
        path = Path(raw_path)
        if not path.is_file():
            raise CommandError(f"ملف الترخيص غير موجود: {path}. ضع license.json في مجلد license بجوار ملف التشغيل.")
        machine_id = (options["machine"] or os.environ.get("ERP_MACHINE_ID") or "").strip()
        try:
            license_ = licensing.load_license_file(path, machine_id=machine_id)
        except licensing.LicenseError as exc:
            raise CommandError(str(exc)) from exc
        if not options["quiet"]:
            self.stdout.write(self.style.SUCCESS(f"الترخيص سليم — {license_.summary_ar()}"))
