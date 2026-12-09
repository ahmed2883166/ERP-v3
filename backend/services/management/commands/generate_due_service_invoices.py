"""توليد فواتير اشتراكات الخدمة المستحقة كمسودات للمراجعة.

الاستخدام (cron / Task Scheduler):
    python manage.py generate_due_service_invoices
    python manage.py generate_due_service_invoices --as-of 2026-12-31
    python manage.py generate_due_service_invoices --company-id 1

إعادة التشغيل آمنة: الدورة الموجودة لا تُنشأ ثانية ولا تُرحَّل أي
فاتورة تلقائيًا.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

from core.models import Company
from services.services import generate_due_invoices


class Command(BaseCommand):
    help = "توليد دورات فوترة اشتراكات الخدمة المستحقة كفواتير مبيعات مسودة."

    def add_arguments(self, parser):
        parser.add_argument("--as-of", dest="as_of", help="تاريخ الاستحقاق YYYY-MM-DD (الافتراضي اليوم)")
        parser.add_argument("--company-id", dest="company_id", type=int, help="شركة واحدة فقط")

    def handle(self, *args, **options):
        as_of = None
        if options.get("as_of"):
            try:
                as_of = datetime.date.fromisoformat(options["as_of"])
            except ValueError as exc:
                raise CommandError("تاريخ --as-of غير صحيح (YYYY-MM-DD).") from exc
        company = None
        if options.get("company_id"):
            company = Company.objects.filter(pk=options["company_id"]).first()
            if company is None:
                raise CommandError("الشركة غير موجودة.")
        result = generate_due_invoices(company=company, as_of=as_of)
        for row in result["created"]:
            self.stdout.write(
                self.style.SUCCESS(
                    f"OK: عقد {row['contract']} — فترة {row['period_start']} — "
                    f"فاتورة مسودة {row['invoice_number']} بقيمة اشتراك {row['amount']}"
                )
            )
        for row in result["errors"]:
            self.stdout.write(
                self.style.ERROR(f"FAILED: عقد {row['contract']} — فترة {row['period']} — {row['error']}")
            )
        for row in result["needs_release"]:
            self.stdout.write(
                self.style.WARNING(
                    f"NEEDS RELEASE: عقد {row['contract']} ({row['contract_title']}) — "
                    f"فترة {row['period_start']} إلى {row['period_end']} — {row['message']}"
                )
            )
        self.stdout.write(
            f"انتهى: {len(result['created'])} دورة جديدة، {result['existing']} موجودة، "
            f"{len(result['needs_release'])} دورة تحتاج تحريرًا، "
            f"{len(result['errors'])} فاشلة حتى {result['as_of']}."
        )
