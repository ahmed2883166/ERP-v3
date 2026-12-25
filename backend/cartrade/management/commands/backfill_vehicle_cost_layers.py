"""ربط طبقات تكلفة العربيات القديمة بسيريالاتها — تشغيل واحد بعد النشر.

هجرة 0060 أضافت `StockCostLayer.serial` بلا تعبئة: العربيات المستلمة قبلها
طبقاتها غير موسومة، فتكلفة بيعها تفضل تُصرف FIFO من طبقة عربية أخرى (عيب
CAR-1 على البيانات القائمة) والشطب يرفضها لأن سيريالها بلا طبقة موسومة.

الأمر يربط كل طبقة بسيريال عربيتها بدليل المستند (بند فاتورة الشراء الذي
أنشأها)، ولا يخمّن: ما لا يطابق يُطبع في «تحتاج مراجعة بالعين» مع السبب.
آمن عند إعادة التشغيل، و`--dry-run` يعرض النتيجة بلا أي كتابة.
"""

from django.core.management.base import BaseCommand

from cartrade.services import backfill_vehicle_cost_layers


class Command(BaseCommand):
    help = "ربط طبقات تكلفة العربيات المستلمة قبل CAR-1 بسيريالاتها (مرة واحدة بعد النشر)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--dry-run", action="store_true", help="عرض ما سيُربط بلا كتابة")

    def handle(self, *args, **options):
        result = backfill_vehicle_cost_layers(company=options["company"], dry_run=options["dry_run"])
        prefix = "تجربة بلا كتابة — " if result["dry_run"] else ""
        self.stdout.write(f"{prefix}تم ربط طبقات {len(result['bound'])} عربية.")
        self.stdout.write(f"مربوطة من قبل (لم تُمسّ): {len(result['already'])}")
        self.stdout.write(f"بلا شراء مرحّل (لا طبقة لها أصلًا): {len(result['no_purchase'])}")
        self.stdout.write(f"خارج المخزون (مباعة/مرتجعة/تالفة): {len(result['not_in_stock'])}")
        self.stdout.write(f"تحتاج مراجعة بالعين: {len(result['unmatched'])}")
        if result["not_serial_tracked"]:
            self.stdout.write(f"{len(result['not_serial_tracked'])} رصيد افتتاحي مش متتبّع بالسيريال — مش محتاج ربط")
        for item in result["unmatched"]:
            if item.get("vehicle_id"):
                where = f"عربية {item['vehicle_id']}، بند شراء {item['purchase_invoice_line_id']}"
            else:
                where = f"رصيد افتتاحي {item.get('opening_stock_id')}"
            self.stdout.write(f"  - {item['chassis_number']} ({where}): {item['reason']}")
        if result["not_in_stock"]:
            self.stdout.write("خارج المخزون بالتفصيل:")
            for item in result["not_in_stock"]:
                self.stdout.write(f"  - شاسيه {item['chassis_number']}: {item['reason']}")
