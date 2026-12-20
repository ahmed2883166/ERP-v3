"""تطبيق أحداث التأمين المستحقة على ملفات الموظفين (M-051).

الحالة التأمينية تُحفظ على بطاقة الموظف، وأحداث «اشتراك/إيقاف/تعديل أجر»
المستقبلية تُطبَّق عند حلول تاريخها. الاحتساب يلحق الملف بنداء اليوم، لكن
شركة لا تحسب مرتبات شهريًا كانت تبقى على حالة قديمة في الشاشات والتقارير.
هذا الأمر يُشغَّل يوميًا (cron) فيلحق كل ملفات الشركة بحالة اليوم.
"""

from django.core.management.base import BaseCommand

from hr.models import Employee
from hr.services import sync_insurance_state
from core.clock import today as clock_today


class Command(BaseCommand):
    help = "تطبيق أحداث التأمين المستحقة حتى اليوم على ملفات الموظفين."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="رقم الشركة (الافتراضي: كل الشركات)")

    def handle(self, *args, **options):
        today = clock_today()
        employees = Employee.objects.all()
        if options["company"]:
            employees = employees.filter(company_id=options["company"])
        changed = 0
        for employee in employees.iterator():
            if sync_insurance_state(employee, as_of=today):
                changed += 1
        self.stdout.write(self.style.SUCCESS(f"تم تحديث {changed} ملف موظف بتاريخ {today}."))
