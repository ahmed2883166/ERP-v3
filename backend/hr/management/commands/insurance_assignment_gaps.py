"""موظفون مؤمَّن عليهم بلا بنود التأمينات النظامية — تقرير ما قبل النشر.

الحارس في calculate_payroll_cycle يوقف أي دورة فيها موظف مؤمَّن بلا إسناد
INS-EMP/INS-EMPR. الأمر ده يطلّع المتأثرين ببنودهم الناقصة قبل ما أحمد
يفتح دورة مرتبات، فيصلّح الإسناد بدل ما يتفاجئ بدورة موقوفة.

المدى: `--cycle` يقيس على فترة الدورة نفسها (نهاية فترة الدورة هي الافتراضي)،
أو `--period-start/--period-end` لفترة يدوية، أو `--as-of` لتاريخ واحد.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

from hr.models import PayrollCycle
from hr.services import insurance_assignment_gaps


def _parse_date(value, label):
    if value in (None, ""):
        return None
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise CommandError(f"{label} غير صحيح — استخدم YYYY-MM-DD.") from exc


class Command(BaseCommand):
    help = (
        "يعرض الموظفين المؤمَّن عليهم الناقص إسنادهم النظامي (INS-EMP/INS-EMPR). "
        "بلا خيارات: كل الشركات وبتاريخ اليوم — الافتراضي هو اليوم."
    )

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="رقم الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--cycle", type=int, default=None, help="رقم دورة المرتبات — يُقاس على فترتها")
        parser.add_argument("--as-of", dest="as_of", default=None, help="تاريخ واحد YYYY-MM-DD (افتراضي: اليوم)")
        parser.add_argument("--period-start", dest="period_start", default=None, help="بداية فترة YYYY-MM-DD")
        parser.add_argument("--period-end", dest="period_end", default=None, help="نهاية فترة YYYY-MM-DD")

    def handle(self, *args, **options):
        from core.models import Company

        as_of = _parse_date(options["as_of"], "--as-of")
        period_start = _parse_date(options["period_start"], "--period-start")
        period_end = _parse_date(options["period_end"], "--period-end")
        if options["cycle"]:
            cycle = PayrollCycle.objects.filter(pk=options["cycle"]).only("period_start", "period_end").first()
            if cycle is None:
                raise CommandError("دورة المرتبات غير موجودة.")
            period_start, period_end = cycle.period_start, cycle.period_end
        if as_of and (period_start or period_end):
            raise CommandError("استخدم --as-of أو فترة، لا الاثنين معًا.")
        if period_start and not period_end:
            period_end = period_start
        if period_end and not period_start:
            period_start = period_end

        companies = Company.objects.all()
        if options["company"]:
            companies = companies.filter(pk=options["company"])
        total = 0
        for company in companies.order_by("pk"):
            gaps = insurance_assignment_gaps(company, as_of=as_of, period_start=period_start, period_end=period_end)
            if not gaps:
                continue
            scope = f"{period_start} ← {period_end}" if period_start else (as_of or "اليوم")
            self.stdout.write(f"الشركة {company.pk} — {company.name} (المدى: {scope}):")
            for employee, missing in gaps:
                total += 1
                branch = employee.branch.name if employee.branch_id else "بلا فرع"
                self.stdout.write(f"  {employee.code} — {employee.full_name_ar} ({branch}): ناقص {'، '.join(missing)}")
        if total == 0:
            self.stdout.write("لا يوجد موظف مؤمَّن عليه بإسناد نظامي ناقص.")
        else:
            self.stdout.write(f"الإجمالي: {total} موظف يحتاج إصلاح إسناد قبل احتساب المرتبات.")
