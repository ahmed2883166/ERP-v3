"""إعادة حساب الأرصدة الشهرية المخزّنة من سطور القيود الفعّالة.

الاستخدام:
    python manage.py recompute_balances            # كل الشركات
    python manage.py recompute_balances --company 3
    # cron ليلي (اختياري — الترحيل نفسه يحدّث شهر القيد فورًا):
    # 0 3 * * * cd /path/to/erp-v3/backend && /path/to/.venv/bin/python manage.py recompute_balances >> /var/log/erp-v3-balances.log 2>&1
"""

from django.core.management.base import BaseCommand, CommandError

from accounting.services import recompute_all_balances, recompute_period_balances
from core.models import Company


class Command(BaseCommand):
    help = "إعادة حساب الأرصدة الشهرية المخزّنة (AccountPeriodBalance) من القيود الفعّالة."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--year", type=int, help="السنة — مع --month لإعادة شهر واحد")
        parser.add_argument("--month", type=int, help="الشهر (1-12) — مع --year لإعادة شهر واحد")

    def handle(self, *args, **options):
        companies = Company.objects.all()
        if options["company"]:
            companies = companies.filter(pk=options["company"])
            if not companies.exists():
                raise CommandError(f"لا توجد شركة بالمعرّف {options['company']}.")
        if bool(options["year"]) != bool(options["month"]):
            raise CommandError("--year و --month معًا أو لا شيء.")
        total_months = total_rows = 0
        for company in companies:
            if options["year"]:
                rows = recompute_period_balances(company, options["year"], options["month"])
                total_months += 1
                total_rows += rows
            else:
                months, rows = recompute_all_balances(company)
                total_months += months
                total_rows += rows
            self.stdout.write(f"{company.name}: أُعيد حساب {total_months} شهرًا ({total_rows} صفًا).")
        self.stdout.write(self.style.SUCCESS(f"انتهى: {total_months} شهرًا، {total_rows} صفًا."))
