"""عدّ أسعار الخطوط غير الصالحة (صفر أو أقل) دون تعديل أي صف.

الاستخدام:
    python manage.py invalid_route_prices              # كل الشركات
    python manage.py invalid_route_prices --company 3
    python manage.py invalid_route_prices --limit 50

الغرض: الصفوف القديمة التي أُنشئت قبل تحقّق «السعر > 0» تُترك كما هي (إيقافها
التلقائي كان سيوقف فوترة شغّالة)، وهذا الأمر يعطي عدًّا واضحًا بها لتُعالج
يدويًا عند الحاجة.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from core.models import Company
from logistics.models import RoutePrice


class Command(BaseCommand):
    help = "عدّ أسعار الخطوط غير الصالحة (أقل من أو تساوي صفرًا) دون تعديلها."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--limit", type=int, default=20, help="أقصى عدد صفوف تُعرض (افتراضي: 20)")

    def handle(self, *args, **options):
        limit = max(options["limit"], 0)
        qs = RoutePrice.objects.filter(price__lte=0).select_related("company", "shipper")
        if options["company"]:
            if not Company.objects.filter(pk=options["company"]).exists():
                raise CommandError(f"لا توجد شركة بالمعرّف {options['company']}.")
            qs = qs.filter(company_id=options["company"])
        total = qs.count()
        self.stdout.write(f"أسعار خطوط غير صالحة (السعر <= 0): {total}")
        for row in qs.values("company__name").annotate(n=Count("id")).order_by("-n"):
            self.stdout.write(f"  - {row['company__name']}: {row['n']}")
        for price in qs.order_by("company_id", "id")[:limit]:
            self.stdout.write(
                f"  #{price.pk} شركة={price.company.name} مشحون={price.shipper.name} "
                f"سعر={price.price} من={price.effective_from} إلى={price.effective_to or '—'}"
            )
        if total > limit:
            self.stdout.write(f"  ... و{total - limit} صفًا آخر (استخدم --limit لعرض أكثر).")
