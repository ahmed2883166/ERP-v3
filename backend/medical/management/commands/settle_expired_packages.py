"""تسوية الباقات المنتهية بمتبقٍّ حسب سياسة الشركة.

يُشغَّل يدويًا من الكونسول (تثبيت ويندوز عادي): بلا أي وسيط يمر على كل
الشركات التي عندها باقة منتهية فعّالة، وكل شركة بسياساتها. فشل شركة واحدة
لا يوقف الباقي: يُطبع تحذير باسمها ويُكمَل، والأمر ينتهي بنجاح.
"""

from django.core.management.base import BaseCommand

from core.clock import today as clock_today
from core.models import Company
from medical.models import PatientPackage
from medical.services import settle_expired_packages_by_policy


class Command(BaseCommand):
    help = "يعترف بمتبقي الباقات المنتهية إيرادًا حسب سياسة الشركة (revenue/none)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="معرّف شركة واحدة (الافتراضي: كل الشركات)")
        parser.add_argument("--as-of", type=str, default=None, help="تاريخ التشغيل YYYY-MM-DD (الافتراضي: اليوم)")

    def handle(self, *args, **options):
        day = options["as_of"] or clock_today()
        # الشركات التي عندها باقة منتهية فعّالة فقط: لا نُنشئ إعدادات طبية
        # لشركات لا تعمل بالطبي أصلًا.
        pending_company_ids = (
            PatientPackage.objects.filter(
                status=PatientPackage.Status.ACTIVE,
                expires_on__lt=day,
            )
            .values_list("company_id", flat=True)
            .distinct()
        )
        companies = Company.objects.filter(pk__in=list(pending_company_ids)).order_by("id")
        if options["company"]:
            companies = companies.filter(pk=options["company"])
        total = 0
        failed = []
        for company in companies:
            try:
                settled = settle_expired_packages_by_policy(company, as_of=day)
            except Exception as exc:  # شركة واحدة لا تُسقط التشغيل كله
                failed.append(company.pk)
                self.stderr.write(self.style.WARNING(f"تحذير — شركة {company.pk}: تعذّرت تسوية باقاتها ({exc}) — تُخطّى."))
                continue
            if settled:
                total += len(settled)
                self.stdout.write(f"شركة {company.pk}: سُوّيت {len(settled)} باقة منتهية.")
        self.stdout.write(self.style.SUCCESS(f"إجمالي الباقات المسوّاة: {total}"))
        if failed:
            self.stdout.write(
                self.style.WARNING(f"شركات تعذّرت: {', '.join(str(pk) for pk in failed)} — راجع التحذيرات أعلاه.")
            )
