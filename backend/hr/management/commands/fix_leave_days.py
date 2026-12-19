"""إصلاح جماعي لأيام الإجازات القديمة — تُقرأ الآن في الترحيل والرصيد.

قبل بند M-062 كان حقل «عدد الأيام» يُكتب بيد: إجازة 30 يومًا مسجلة 0.5،
وإجازة شهر مسجلة 31 (بالجُمَع)، وإجازة أسبوع مسجلة 7. الحقل صار مشتقًا من
أيام العمل على الإدخال الجديد، لكن الصفوف القديمة بقيت على أرقامها — ومع
ترحيل الرصيد (M-057) بقت الأرقام الغلط تتراكم عبر السنين.

الأمر يقرأ كل طلب ويقارن المسجَّل بأيام العمل في مدته، ويصلح المخالف.
**بلا `--apply` لا يُحفظ شيء** — عرض فقط، والشركة كلها أو `--company`.

الاستثناء الوحيد المقبول: نصف يوم (0.5) على تاريخ واحد فيه يوم عمل واحد.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from audit.services import log_action
from hr.models import LeaveRequest, PayrollCycle
from hr.services import _leave_working_days

HALF_DAY = Decimal("0.5")


def _inside_posted_payroll(leave):
    """هل تقع الإجازة داخل دورة مرتبات مرحّلة أو مصروفة؟"""
    return PayrollCycle.objects.filter(
        company=leave.employee.company,
        status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        period_start__lte=leave.end_date,
        period_end__gte=leave.start_date,
    ).exists()


class Command(BaseCommand):
    help = "يصلح حقل «عدد الأيام» في طلبات الإجازة القديمة ليطابق أيام العمل في مدتها. بلا --apply: عرض فقط."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="رقم الشركة (افتراضي: كل الشركات)")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="احفظ التعديلات فعليًا (بلا هذا الخيار: عرض فقط)",
        )
        parser.add_argument(
            "--include-closed",
            dest="include_closed",
            action="store_true",
            help="اشمل المرفوضة والملغاة كمان (لا تؤثر في الرصيد، الافتراضي تجاهلها)",
        )
        parser.add_argument(
            "--include-posted-payroll",
            dest="include_posted_payroll",
            action="store_true",
            help="اسمح بتعديل إجازة معتمدة داخل دورة مرتبات مرحّلة/مصروفة (الافتراضي: تُعرض ولا تُلمس)",
        )

    def handle(self, *args, **options):
        from core.models import Company

        companies = Company.objects.all()
        if options["company"]:
            companies = companies.filter(pk=options["company"])
            if not companies.exists():
                raise CommandError("الشركة غير موجودة.")

        statuses = [LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED]
        if options["include_closed"]:
            statuses += [LeaveRequest.Status.REJECTED, LeaveRequest.Status.CANCELLED]

        apply_changes = bool(options["apply"])
        total_rows = 0
        total_fixed = 0
        total_blocked = 0
        for company in companies.order_by("pk"):
            rows = (
                LeaveRequest.objects.filter(employee__company=company, status__in=statuses)
                .select_related("employee")
                .order_by("employee__code", "start_date", "pk")
            )
            fixes = []
            blocked = []
            for leave in rows:
                total_rows += 1
                working = _leave_working_days(leave.employee, leave.start_date, leave.end_date)
                if working <= 0:
                    blocked.append((leave, "لا أيام عمل في المدة — تحتاج مراجعة يدوية"))
                    continue
                if leave.days == working:
                    continue
                # نصف يوم صريح على تاريخ واحد: الرقم المسجَّل صحيح كما هو.
                if working == 1 and leave.days == HALF_DAY:
                    continue
                if not options["include_posted_payroll"] and _inside_posted_payroll(leave):
                    blocked.append((leave, "داخل دورة مرتبات مرحّلة/مصروفة — رصيد فترة مدفوعة يتغيّر بأثر رجعي"))
                    continue
                fixes.append((leave, working))
            if not fixes and not blocked:
                continue
            self.stdout.write(f"الشركة {company.pk} — {company.name}:")
            for leave, working in fixes:
                self.stdout.write(
                    f"  #{leave.pk} {leave.employee.code} — {leave.employee.full_name_ar}: "
                    f"{leave.start_date} ← {leave.end_date} | المسجل {leave.days} → {working} "
                    f"({leave.get_status_display()})"
                )
            for leave, reason in blocked:
                self.stdout.write(
                    f"  #{leave.pk} {leave.employee.code}: {leave.start_date} ← {leave.end_date} — {reason} (لم تُلمس)."
                )
            total_fixed += len(fixes)
            total_blocked += len(blocked)

            if apply_changes and fixes:
                with transaction.atomic():
                    for leave, working in fixes:
                        before = leave.days
                        leave.days = working
                        leave.save(update_fields=("days",))
                        log_action(
                            user=None,
                            company=company,
                            action="update",
                            resource_type="leave_request",
                            object_id=leave.pk,
                            label=f"إجازة {leave.employee.full_name_ar} {leave.start_date} — {leave.end_date}",
                            details={
                                "event": "leave_days_data_fix",
                                "before": str(before),
                                "after": str(working),
                            },
                        )

        scope = f"الشركة {options['company']}" if options["company"] else "كل الشركات"
        self.stdout.write(
            f"المدى: {scope} — فُحص {total_rows} طلبًا، يحتاج إصلاحًا {total_fixed}، يحتاج مراجعة يدوية {total_blocked}."
        )
        if apply_changes:
            self.stdout.write(f"حُفظ {total_fixed} تعديلًا، وكل تعديل مسجَّل في التدقيق (leave_days_data_fix).")
        elif total_fixed:
            self.stdout.write("عرض فقط — أعد التشغيل بـ--apply للحفظ.")
