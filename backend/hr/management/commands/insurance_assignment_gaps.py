"""موظفون مؤمَّن عليهم بلا بنود التأمينات النظامية — تقرير ما قبل النشر.

الحارس في calculate_payroll_cycle يوقف أي دورة فيها موظف مؤمَّن بلا إسناد
INS-EMP/INS-EMPR. الأمر ده يطلّع المتأثرين ببنودهم الناقصة قبل ما أحمد
يفتح دورة مرتبات، فيصلّح الإسناد بدل ما يتفاجئ بدورة موقوفة.
"""

from django.core.management.base import BaseCommand

from hr.services import insurance_assignment_gaps


class Command(BaseCommand):
    help = "يعرض الموظفين المؤمَّن عليهم الناقص إسنادهم النظامي (INS-EMP/INS-EMPR)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="رقم الشركة (افتراضي: كل الشركات)")

    def handle(self, *args, **options):
        from core.models import Company

        companies = Company.objects.all()
        if options["company"]:
            companies = companies.filter(pk=options["company"])
        total = 0
        for company in companies.order_by("pk"):
            gaps = insurance_assignment_gaps(company)
            if not gaps:
                continue
            self.stdout.write(f"الشركة {company.pk} — {company.name}:")
            for employee, missing in gaps:
                total += 1
                branch = employee.branch.name if employee.branch_id else "بلا فرع"
                self.stdout.write(f"  {employee.code} — {employee.full_name_ar} ({branch}): ناقص {'، '.join(missing)}")
        if total == 0:
            self.stdout.write("لا يوجد موظف مؤمَّن عليه بإسناد نظامي ناقص.")
        else:
            self.stdout.write(f"الإجمالي: {total} موظف يحتاج إصلاح إسناد قبل احتساب المرتبات.")
