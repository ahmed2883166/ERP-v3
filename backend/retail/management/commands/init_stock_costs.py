"""تهيئة تكلفة المخزون لمرة واحدة: متوسط/طبقات من الحركات التاريخية."""

from django.core.management.base import BaseCommand

from core.models import Company
from retail.cost_initialization import initialize_stock_costs


class Command(BaseCommand):
    help = "يبني متوسط التكلفة وطبقات FIFO للأرصدة التي لم تُهيَّأ من حركات المخزون التاريخية."

    def add_arguments(self, parser):
        parser.add_argument("--company-id", type=int, default=None, help="شركة واحدة فقط (الافتراضي: كل الشركات).")
        parser.add_argument("--dry-run", action="store_true", help="حساب فقط بلا كتابة.")

    def handle(self, *args, **options):
        company = None
        if options["company_id"]:
            company = Company.objects.filter(pk=options["company_id"]).first()
            if company is None:
                self.stderr.write("الشركة غير موجودة.")
                return
        summary = initialize_stock_costs(company=company, dry_run=options["dry_run"])
        self.stdout.write(
            f"أرصدة: {summary['stocks']} · متوسطات مهيأة: {summary['averages']} · "
            f"طبقات مبنية: {summary['layers']} · بلا تاريخ: {summary['unresolved']} · "
            f"معيارية متخطاة: {summary['skipped']}"
        )
