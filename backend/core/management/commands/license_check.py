"""فحص ترخيص حزمة العميل قبل تشغيل البرنامج.

يستدعيه ملف التشغيل في الحزمة (Start-Admrail.cmd على ويندوز وstart-erp.sh على
لينكس) أول شيء. الرسائل عربية لأنها تُعرض في نافذة التشغيل أمام العميل.

**قرار أحمد (١٧ ديسمبر): بيانات العميل لا تُحبس مقابل فلوس.** لذلك هذا الأمر
لا يوقف التشغيل عند ترخيص منتهٍ أو ناقص أو تالف: يطبع الحالة بوضوح ويخرج بـ0،
ويعمل البرنامج بعدها بوضع القراءة فقط (قراءة + نسخ واسترجاع، وبلا كتابة).
الخروج بغير صفر محجوز لخطأ تشغيلي حقيقي (ملف ترخيص لا يُقرأ منه شيء مثلًا)
أو لطلب صريح بالتحقق الصارم `--strict` (فحص ما قبل التسليم للمورّد).

    erp-backend license_check                     # license/license.json أو ERP_LICENSE_FILE
    erp-backend license_check --file D:\\x\\license.json --machine <id>
    erp-backend license_check --strict            # يخرج بـ1 إن لم يكن الترخيص سليمًا تمامًا
"""

import os
from pathlib import Path

from django.core.management.base import BaseCommand

from core import licensing


class Command(BaseCommand):
    help = "حالة ترخيص العميل: التوقيع وتاريخ الانتهاء وارتباط الجهاز — بلا حجب التشغيل."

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
        parser.add_argument("--quiet", action="store_true", help="لا تطبع شيئًا عند ترخيص سليم.")
        parser.add_argument(
            "--strict",
            action="store_true",
            help="يخرج بغير صفر إن لم يكن الترخيص سليمًا تمامًا (فحص ما قبل التسليم).",
        )

    def handle(self, *args, **options):
        raw_path = (options["file"] or os.environ.get("ERP_LICENSE_FILE") or "license/license.json").strip()
        path = Path(raw_path)
        machine_id = (options["machine"] or os.environ.get("ERP_MACHINE_ID") or "").strip()
        status = licensing.evaluate_file(path, machine_id=machine_id)
        if status.ok:
            if not options["quiet"]:
                self.stdout.write(self.style.SUCCESS(f"الترخيص سليم — {status.message}"))
            return
        if options["strict"]:
            self.stderr.write(self.style.ERROR(f"الترخيص غير سليم — {status.message}"))
            raise SystemExit(1)
        # ليس خطأ تشغيليًا: البرنامج يفتح بوضع القراءة فقط، وبيانات العميل
        # تبقى مقروءة وقابلة للنسخ والاسترجاع.
        self.stdout.write(self.style.WARNING(f"تنبيه — {status.message}"))
        self.stdout.write("البرنامج سيفتح بوضع القراءة فقط: كل الشاشات والتقارير تعمل، والحفظ متوقف حتى يُجدَّد الترخيص.")
        self.stdout.write("النسخ الاحتياطي والاسترجاع يعملان في وضع القراءة فقط.")
