"""توليد قيود القوالب المتكررة المستحقة (ه١).

يُشغَّل يوميًا (مجدولًا) أو يدويًا. الافتراضي توليد **مسودة** يراجعها
المحاسب ويُرحّلها؛ والقالب الذي عليه «ترحيل تلقائي» يُرحَّل عند التوليد.
التشغيل المتكرر آمن: (القالب، تاريخ الاستحقاق) مفتاح واحد فلا يتكرر القيد.
"""

import datetime

from django.core.management.base import BaseCommand

from accounting.services import generate_recurring_journals
from core.models import Company


class Command(BaseCommand):
    help = "يولّد قيود القوالب المتكررة المستحقة حتى تاريخ (مسودة افتراضيًا)."

    def add_arguments(self, parser):
        parser.add_argument("--date", help="حتى تاريخ (YYYY-MM-DD)، افتراضيًا اليوم.")
        parser.add_argument("--company", type=int, help="شركة واحدة فقط.")
        parser.add_argument("--dry-run", action="store_true", help="اعرض ما سيُنشأ بلا كتابة.")

    def handle(self, *args, **options):
        today = datetime.date.fromisoformat(options["date"]) if options.get("date") else None
        company = Company.objects.filter(pk=options["company"]).first() if options.get("company") else None
        result = generate_recurring_journals(today=today, company=company, dry_run=options["dry_run"])
        for row in result["created"]:
            self.stdout.write(f"قيد {row.get('number') or '(معاينة)'} — {row['name']} بتاريخ {row['date']}")
        for row in result["skipped"]:
            self.stdout.write(f"تُخطّي «{row['name']}»: {row['reason']}")
        self.stdout.write(f"أُنشئ {len(result['created'])} — تُخطّي {len(result['skipped'])}")
