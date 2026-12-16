"""تدقيق البنود النظامية (ضريبة شرائح / تأمينات موظف / تأمينات صاحب عمل).

سبب الوجود: قبل حارس عدم التكرار كان ممكن يتعمل أكتر من بند بنفس الطريقة
(ضريبتان أو تأمينان) في الشركة، ووقتها البندان يُحتسبان معًا فيُخصم من
الموظف ضعف المستحق. الأمر ده يقرأ الواقع ويقول إيه الموجود، و`--apply`
يوقف الزيادة (is_active=False) بدل حذفها حتى لا تنكسر إسنادات أو قسائم
قديمة. البند الباقي هو الأكثر إسنادًا للموظفين، والتعادل يحسمه الأقدم.
"""

from django.core.management.base import BaseCommand, CommandError

from hr.models import EmployeeComponent, PayrollComponent

STATUTORY_METHODS = (
    PayrollComponent.Method.PROGRESSIVE_TAX,
    PayrollComponent.Method.EMPLOYEE_INSURANCE,
    PayrollComponent.Method.EMPLOYER_INSURANCE,
)


class Command(BaseCommand):
    help = "يعرض البنود النظامية المكررة لكل شركة ويوقف الزيادة بـ--apply."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="رقم الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--apply", action="store_true", help="أوقف البنود المكررة بدل العرض فقط")

    def handle(self, *args, **options):
        queryset = PayrollComponent.objects.all()
        if options["company"]:
            queryset = queryset.filter(company_id=options["company"])
        company_ids = sorted({row for row in queryset.values_list("company_id", flat=True) if row})
        if not company_ids:
            raise CommandError("لا توجد بنود مرتبات لأي شركة.")

        total_duplicates = 0
        for company_id in company_ids:
            components = list(
                PayrollComponent.objects.filter(company_id=company_id).select_related("company").order_by("id")
            )
            company_name = components[0].company.name if components else str(company_id)
            self.stdout.write(f"== شركة {company_id} — {company_name}")
            for method in STATUTORY_METHODS:
                same_method = [c for c in components if c.method == method]
                if not same_method:
                    self.stdout.write(f"  {method}: لا يوجد بند — الشركة تحتاج زرع البنود النظامية.")
                    continue
                counts = {c.pk: EmployeeComponent.objects.filter(component=c).count() for c in same_method}
                active = [c for c in same_method if c.is_active]
                for component in same_method:
                    mark = "مكرر" if len(active) > 1 and component in active else "الأساسي"
                    state = "نشط" if component.is_active else "موقوف"
                    self.stdout.write(
                        f"  {method}: #{component.pk} {component.code} — {component.name_ar} "
                        f"[{state}] إسنادات={counts[component.pk]} {mark if len(same_method) > 1 else ''}"
                    )
                if len(active) <= 1:
                    continue
                keeper = max(active, key=lambda c: (counts[c.pk], -c.pk))
                duplicates = [c for c in active if c.pk != keeper.pk]
                total_duplicates += len(duplicates)
                self.stdout.write(
                    f"    -> يبقى #{keeper.pk} {keeper.code}، ويتوقف: "
                    + ", ".join(f"#{c.pk} {c.code}" for c in duplicates)
                )
                if options["apply"]:
                    for component in duplicates:
                        component.is_active = False
                        component.save(update_fields=["is_active"])
                    self.stdout.write("    -> تم الإيقاف.")
                else:
                    self.stdout.write("    -> للمعاينة فقط؛ أعد التشغيل بـ--apply للإيقاف.")

        if total_duplicates and not options["apply"]:
            self.stdout.write(f"إجمالي البنود المكررة: {total_duplicates} (لم يتغير شيء).")
        elif total_duplicates:
            self.stdout.write(f"إجمالي البنود الموقوفة: {total_duplicates}.")
        else:
            self.stdout.write("لا يوجد تكرار في البنود النظامية.")
