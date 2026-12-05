"""خدمات الموارد البشرية: محرك احتساب المرتبات والترحيل والصرف والتسويات.

آلية البرنامج القديم نفسها (نفس ترتيب الاحتساب: تأمينات الموظف أولًا
فتخفض الوعاء الضريبي، ثم الضريبة، ثم حصة صاحب العمل؛ ونفس قواعد
الأيام المستحقة والإجازات بدون راتب والسلف)، بكود جديد.

الفروق المقصودة (الضبط):
- الضريبة لا تأتي من إعدادات مجموعة القواعد أبدًا، بل من إصدار جدول
  ضريبي مؤرخ السريان (TaxTableVersion) يُحلّ حسب بلد الشركة وتاريخ
  الدورة؛ وغياب الإصدار الساري = رفض بصوت عالٍ، لا احتساب صامت.
- بلد الشركة يختار الحزمة (مصر/السعودية)؛ السعودية بلا ضريبة دخل
  أصلًا، وGOSI بدلًا منها.
- العكس دائمًا بقيد/حركة عكسية موثقة، لا حذف صامت أبدًا.
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import (
    EFFECTIVE_STATUSES,
    get_or_create_account,
    post_journal,
    reverse_journal,
)
from audit.services import log_action
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import (
    AttendanceRecord,
    Employee,
    EmployeeComponent,
    EmployeeLoan,
    LeaveRequest,
    LoanInstallment,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollPosting,
    PayrollResult,
    PayrollResultLine,
    PayrollRuleSet,
    TaxTable,
    TaxTableVersion,
)
from .tax_data import (
    EGYPT_LAW_7_2024_BRACKET_GROUPS,
    EGYPT_LAW_7_2024_EXEMPTION,
    EGYPT_LAW_7_2024_VALID_FROM,
)
from .tax_packs import get_tax_pack, pack_insurance_config

CENT = Decimal("0.01")


def money(value):
    """تحويل القيمة إلى مبلغ عشري آمن للاستخدام في الحسابات المالية."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def salary_for_date(employee, target_date):
    """استخراج الراتب الأساسي الساري للموظف في التاريخ المحدد."""
    history = employee.salary_history.filter(effective_date__lte=target_date).order_by("-effective_date", "-id").first()
    if history:
        return history.new_salary
    first = employee.salary_history.order_by("effective_date", "id").first()
    return first.previous_salary if first else employee.basic_salary


def _config_decimal(section, key):
    """قراءة قيمة عشرية من إعدادات القواعد — غيابها خطأ صريح."""
    if key not in section or section[key] in (None, ""):
        raise ValidationError(f"إعداد القاعدة القانونية ({key}) غير مكتمل.")
    try:
        return Decimal(str(section[key]))
    except Exception as exc:
        raise ValidationError(f"قيمة إعداد القاعدة القانونية ({key}) غير صحيحة.") from exc


def resolve_tax_config(country, on_date):
    """إعدادات ضريبة الدخل السارية لبلد في تاريخ معين.

    مصر: من الإصدار الساري للجدول (يرفض بصوت عالٍ إن لم يوجد).
    السعودية: None — لا ضريبة دخل على الرواتب.
    بلد بلا حزمة: رفض بصوت عالٍ.
    """
    pack = get_tax_pack(country)
    if not pack["has_income_tax"]:
        return None
    version = TaxTableVersion.effective_for(country, on_date)
    return version.tax_config()


def calculate_component(
    component,
    assigned_value,
    basic_salary,
    payable_days,
    overtime_hours,
    daily_divisor,
    friday_days,
    rule_configuration=None,
    taxable_base=None,
    insurance_base=None,
):
    """احتساب قيمة عنصر المرتب وفق نوعه وقواعده ومدخلاته."""
    value = assigned_value if assigned_value is not None else component.default_value
    rule_configuration = rule_configuration or {}
    taxable_base = taxable_base if taxable_base is not None else basic_salary
    insurance_base = insurance_base if insurance_base is not None else basic_salary
    if component.method == component.Method.FIXED:
        amount = value
    elif component.method == component.Method.PERCENT_BASIC:
        amount = basic_salary * value / Decimal("100")
    elif component.method == component.Method.PER_DAY:
        amount = value * payable_days
    elif component.method == component.Method.PER_HOUR:
        amount = value * overtime_hours
    elif component.method == component.Method.FRIDAY_DOUBLE_DAY:
        amount = basic_salary / daily_divisor * Decimal("2") * friday_days
    elif component.method in (
        component.Method.EMPLOYEE_INSURANCE,
        component.Method.EMPLOYER_INSURANCE,
    ):
        insurance = rule_configuration.get("insurance") or {}
        minimum = _config_decimal(insurance, "min_base")
        maximum = _config_decimal(insurance, "max_base")
        rate_key = "employee_rate" if component.method == component.Method.EMPLOYEE_INSURANCE else "employer_rate"
        rate = _config_decimal(insurance, rate_key)
        if minimum < 0 or maximum < minimum or rate < 0 or rate > 100:
            raise ValidationError("إعدادات التأمينات غير صحيحة؛ راجع الحد الأدنى والأقصى والنسبة.")
        contribution_base = min(max(insurance_base, minimum), maximum)
        amount = contribution_base * rate / Decimal("100")
    elif component.method == component.Method.PROGRESSIVE_TAX:
        tax = rule_configuration.get("tax") or {}
        exemption = _config_decimal(tax, "annual_personal_exemption")
        annual_taxable = max(Decimal("0"), taxable_base * Decimal("12") - exemption)
        annual_taxable = (annual_taxable / Decimal("10")).to_integral_value(rounding=ROUND_DOWN) * Decimal("10")
        bracket_groups = tax.get("annual_bracket_groups")
        if isinstance(bracket_groups, list) and bracket_groups:
            selected_group = next(
                (
                    group
                    for group in bracket_groups
                    if group.get("income_max") in (None, "") or annual_taxable <= Decimal(str(group["income_max"]))
                ),
                None,
            )
            brackets = selected_group.get("brackets") if selected_group else None
        else:
            brackets = tax.get("annual_brackets")
        if exemption < 0 or not isinstance(brackets, list) or not brackets:
            raise ValidationError("شرائح ضريبة المرتبات غير مكتملة أو لا تغطي الوعاء السنوي.")
        lower = Decimal("0")
        annual_tax = Decimal("0")
        has_open_ended_bracket = False
        covered = annual_taxable == 0
        for bracket in brackets:
            if not isinstance(bracket, dict) or "rate" not in bracket:
                raise ValidationError("تعريف شريحة الضريبة غير صحيح.")
            rate = Decimal(str(bracket["rate"]))
            if rate < 0 or rate > 100:
                raise ValidationError("نسبة شريحة الضريبة يجب أن تكون بين صفر و100.")
            upper_value = bracket.get("up_to")
            if upper_value in (None, ""):
                has_open_ended_bracket = True
                annual_tax += max(Decimal("0"), annual_taxable - lower) * rate / Decimal("100")
                break
            upper = Decimal(str(upper_value))
            if upper <= lower:
                raise ValidationError("حدود شرائح الضريبة يجب أن تكون تصاعدية.")
            annual_tax += max(Decimal("0"), min(annual_taxable, upper) - lower) * rate / Decimal("100")
            if annual_taxable <= upper:
                covered = True
                break
            lower = upper
        if not has_open_ended_bracket and not covered and annual_taxable > lower:
            raise ValidationError("شرائح الضريبة لا تغطي كامل الوعاء السنوي.")
        amount = annual_tax / Decimal("12")
    else:
        amount = value
    return money(amount)


def _rule_configuration_for(cycle, employee):
    """إعدادات الاحتساب لدورة وموظف: قواعد التأمينات + ضريبة الإصدار الساري.

    التأمينات من مجموعة قواعد الدورة؛ والضريبة من إصدار الجدول الساري
    على نهاية الفترة (مصر) — وغياب أي منهما رفض صريح قبل الاحتساب.
    """
    rule_set = cycle.rule_set
    if rule_set is None:
        raise ValidationError("دورة المرتبات بلا مجموعة قواعد؛ اختر مجموعة قواعد سارية قبل الاحتساب.")
    configuration = rule_set.configuration.copy() if isinstance(rule_set.configuration, dict) else {}
    if cycle.company.country == "SA":
        # GOSI: سعودي وغير سعودي بنسب مختلفة حسب جنسية الموظف، والشريحة
        # المتصاعدة للنظام الجديد حسب تاريخ نهاية الدورة.
        configuration["insurance"] = pack_insurance_config(
            "SA",
            is_saudi_national=employee.is_saudi_national,
            on_date=cycle.period_end,
            is_new_law=getattr(employee, "is_gosi_new_law", False),
        )
        configuration["tax"] = None
    else:
        configuration["tax"] = resolve_tax_config(cycle.company.country, cycle.period_end)
    return configuration


def _models_q_end(start_date):
    return Q(effective_to__isnull=True) | Q(effective_to__gte=start_date)


@transaction.atomic
def calculate_payroll_cycle(cycle_id, actor=None):
    """احتساب دورة المرتبات ومكوناتها واستقطاعاتها للموظفين المشمولين."""
    cycle = PayrollCycle.objects.select_for_update(of=("self",)).select_related("company", "rule_set").get(pk=cycle_id)
    if cycle.status not in (
        PayrollCycle.Status.DRAFT,
        PayrollCycle.Status.CALCULATED,
        PayrollCycle.Status.REVIEW,
    ):
        raise ValidationError("لا يمكن إعادة احتساب دورة معتمدة أو مرحلة أو مصروفة.")
    if cycle.rule_set_id:
        if not cycle.rule_set.is_active or cycle.rule_set.country != cycle.company.country:
            raise ValidationError("مجموعة القواعد غير نشطة أو لا تطابق بلد الشركة.")
        if cycle.company.country == "SA" and (cycle.rule_set.configuration or {}).get("tax"):
            raise ValidationError("لا يجوز تطبيق ضريبة دخل على رواتب الموظفين في السعودية؛ راجع إعدادات GOSI.")
        if cycle.rule_set.effective_from > cycle.period_start or (
            cycle.rule_set.effective_to and cycle.rule_set.effective_to < cycle.period_end
        ):
            raise ValidationError("مجموعة القواعد لا تغطي كامل فترة المرتبات.")
    if (
        PayrollCycle.objects.filter(
            company=cycle.company,
            period_start__lte=cycle.period_end,
            period_end__gte=cycle.period_start,
        )
        .exclude(pk=cycle.pk)
        .exists()
    ):
        raise ValidationError("توجد دورة مرتبات أخرى تتداخل مع هذه الفترة؛ راجع الدورات قبل الاحتساب.")
    active_employee = (
        Q(
            status__in=(
                Employee.Status.ACTIVE,
                Employee.Status.LEAVE,
                Employee.Status.UNPAID_LEAVE,
            )
        )
        & ~Q(
            employment_status__in=(
                Employee.EmploymentStatus.RESIGNED,
                Employee.EmploymentStatus.RETIRED,
            )
        )
        & (Q(termination_date__isnull=True) | Q(termination_date__gte=cycle.period_start))
        & (Q(pension_date__isnull=True) | Q(pension_date__gte=cycle.period_start))
    )
    no_exit_date_before_period = (Q(termination_date__isnull=True) | Q(termination_date__gte=cycle.period_start)) & (
        Q(pension_date__isnull=True) | Q(pension_date__gte=cycle.period_start)
    )
    resigned_in_period = (
        (Q(status=Employee.Status.RESIGNED) | Q(employment_status=Employee.EmploymentStatus.RESIGNED))
        & Q(termination_date__gte=cycle.period_start)
        & no_exit_date_before_period
    )
    retired_in_period = (
        (Q(status=Employee.Status.RETIRED) | Q(employment_status=Employee.EmploymentStatus.RETIRED))
        & (
            Q(pension_date__gte=cycle.period_start)
            | Q(pension_date__isnull=True, termination_date__gte=cycle.period_start)
        )
        & no_exit_date_before_period
    )
    employees = (
        Employee.objects.filter(
            company=cycle.company,
            hire_date__lte=cycle.period_end,
        )
        .filter(active_employee | resigned_in_period | retired_in_period)
        .select_related(
            "currency",
            "branch",
            "department",
        )
    )
    PayrollResultLine.objects.filter(result__cycle=cycle).delete()
    cycle.results.all().delete()
    totals = {
        "earnings": Decimal("0"),
        "employee_deductions": Decimal("0"),
        "employer_share": Decimal("0"),
        "net": Decimal("0"),
        "company_cost": Decimal("0"),
    }
    for employee in employees:
        assignments = (
            EmployeeComponent.objects.filter(
                employee=employee,
                is_active=True,
                effective_from__lte=cycle.period_end,
            )
            .filter(_models_q_end(cycle.period_start))
            .select_related("component")
        )
        employment_start = max(cycle.period_start, employee.hire_date)
        recorded_exit_dates = [
            value for value in (employee.pension_date, employee.termination_date) if value is not None
        ]
        service_end_date = min(recorded_exit_dates) if recorded_exit_dates else None
        employment_end = min(cycle.period_end, service_end_date or cycle.period_end)
        calendar_days = Decimal(max(0, (employment_end - employment_start).days + 1))
        last_day_of_month = (
            (cycle.period_end.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        ).day
        full_calendar_month = (
            cycle.period_start.day == 1
            and cycle.period_end.month == cycle.period_start.month
            and cycle.period_end.year == cycle.period_start.year
            and cycle.period_end.day == last_day_of_month
        )
        attendance = AttendanceRecord.objects.filter(
            employee=employee,
            work_date__range=(employment_start, employment_end),
        )
        base_payable_days = (
            Decimal("30")
            if full_calendar_month and employment_start == cycle.period_start and employment_end == cycle.period_end
            else min(calendar_days, Decimal("30"))
        )
        attendance_unpaid_dates = set(
            attendance.filter(
                status=AttendanceRecord.Status.UNPAID_LEAVE,
            ).values_list("work_date", flat=True)
        )
        unpaid_dates = set(
            attendance.filter(
                status__in=(
                    AttendanceRecord.Status.ABSENT,
                    AttendanceRecord.Status.UNPAID_LEAVE,
                )
            ).values_list("work_date", flat=True)
        )
        approved_unpaid = list(
            LeaveRequest.objects.filter(
                employee=employee,
                status=LeaveRequest.Status.APPROVED,
                kind=LeaveRequest.Kind.UNPAID,
                start_date__lte=employment_end,
                end_date__gte=employment_start,
            ).values_list("start_date", "end_date")
        )
        approved_unpaid_dates = set()
        for leave_start, leave_end in approved_unpaid:
            day = max(leave_start, employment_start)
            final_day = min(leave_end, employment_end)
            while day <= final_day:
                unpaid_dates.add(day)
                approved_unpaid_dates.add(day)
                day += timedelta(days=1)
        payable_days = max(Decimal("0"), base_payable_days - Decimal(len(unpaid_dates)))
        try:
            daily_divisor = Decimal(
                str((cycle.rule_set.configuration if cycle.rule_set_id else {}).get("monthly_daily_divisor", 30))
            )
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("مقسم الراتب اليومي في مجموعة القواعد غير صالح.") from exc
        if not daily_divisor.is_finite() or daily_divisor <= 0:
            raise ValidationError("مقسم الراتب اليومي يجب أن يكون أكبر من صفر.")
        effective_basic_salary = salary_for_date(employee, cycle.period_end)
        has_unpaid_leave_record = LeaveRequest.objects.filter(
            employee=employee,
            status=LeaveRequest.Status.APPROVED,
            kind=LeaveRequest.Kind.UNPAID,
        ).exists()
        static_unpaid_leave = not has_unpaid_leave_record and (
            employee.status == Employee.Status.UNPAID_LEAVE
            or employee.employment_status == Employee.EmploymentStatus.UNPAID_LEAVE
        )
        unpaid_leave_dates = approved_unpaid_dates | attendance_unpaid_dates
        unpaid_leave_active = bool(unpaid_leave_dates) or static_unpaid_leave
        unpaid_leave_employee = static_unpaid_leave or (
            calendar_days > 0 and Decimal(len(unpaid_leave_dates)) >= calendar_days
        )
        basic_amount = (
            Decimal("0.00") if unpaid_leave_employee else money(effective_basic_salary * payable_days / daily_divisor)
        )
        earnings = basic_amount
        overtime_hours = attendance.aggregate(total=Sum("overtime_hours"))["total"] or Decimal("0")
        friday_days = Decimal(attendance.filter(friday_worked=True).count())
        deductions = Decimal("0")
        employer_share = Decimal("0")
        taxable_base = basic_amount
        insurance_base = employee.insurance_wage if employee.is_insured else Decimal("0")
        lines = [
            (
                None,
                "BASIC",
                "الراتب الأساسي",
                "earning",
                basic_amount,
                False,
                {
                    "method": "monthly_prorated",
                    "payable_days": str(payable_days),
                    "daily_divisor": str(daily_divisor),
                },
            )
        ]
        rule_configuration = _rule_configuration_for(cycle, employee)

        def safe_component_amount(*args):
            try:
                return calculate_component(*args)
            except (InvalidOperation, TypeError, ValueError, KeyError, IndexError) as exc:
                raise ValidationError("إعدادات أحد مكونات المرتبات غير صالحة؛ راجع مجموعة القواعد السنوية.") from exc

        statutory_assignments = []
        for assignment in assignments:
            component = assignment.component
            if unpaid_leave_employee and (
                component.kind != component.Kind.EARNING or not component.pay_during_unpaid_leave
            ):
                continue
            if component.method == component.Method.PROGRESSIVE_TAX and cycle.company.country == "SA":
                raise ValidationError(
                    "لا توجد ضريبة دخل على رواتب الموظفين في السعودية؛ أوقف عنصر ضريبة الشرائح واستخدم قواعد GOSI فقط."
                )
            if component.method in (
                component.Method.EMPLOYEE_INSURANCE,
                component.Method.EMPLOYER_INSURANCE,
                component.Method.PROGRESSIVE_TAX,
            ):
                if (
                    component.method
                    in (
                        component.Method.EMPLOYEE_INSURANCE,
                        component.Method.EMPLOYER_INSURANCE,
                    )
                    and not employee.is_insured
                ):
                    continue
                statutory_assignments.append(assignment)
                continue
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                payable_days,
                overtime_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
            )
            if (
                unpaid_leave_active
                and not unpaid_leave_employee
                and component.kind == component.Kind.EARNING
                and not component.pay_during_unpaid_leave
                and component.method
                in (
                    component.Method.FIXED,
                    component.Method.PERCENT_BASIC,
                    component.Method.MANUAL,
                )
            ):
                amount = money(amount * payable_days / base_payable_days) if base_payable_days else Decimal("0.00")
            if component.kind == component.Kind.EARNING:
                earnings += amount
                if component.affects_taxable_base:
                    taxable_base += amount
                if component.affects_insurance_base:
                    insurance_base += amount
            elif component.kind == component.Kind.DEDUCTION:
                deductions += amount
            else:
                employer_share += amount
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    component.kind == component.Kind.EMPLOYER_SHARE,
                    {
                        "method": component.method,
                        "assigned_value": str(assignment.value),
                        "overtime_hours": str(overtime_hours),
                    },
                )
            )
        # تأمينات الموظف أولًا: تخفض الوعاء الضريبي (مصر) قبل الضريبة.
        taxable_base_before_employee_insurance = taxable_base
        for assignment in statutory_assignments:
            component = assignment.component
            if component.method != component.Method.EMPLOYEE_INSURANCE:
                continue
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                payable_days,
                overtime_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
            )
            deductions += amount
            taxable_base = max(Decimal("0"), taxable_base - amount)
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    False,
                    {
                        "method": component.method,
                        "taxable_base_before_employee_insurance": str(taxable_base + amount),
                        "taxable_base": str(taxable_base),
                        "insurance_base": str(insurance_base),
                    },
                )
            )
        for assignment in statutory_assignments:
            component = assignment.component
            if component.method == component.Method.EMPLOYEE_INSURANCE:
                continue
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                payable_days,
                overtime_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
            )
            if component.method == component.Method.PROGRESSIVE_TAX:
                deductions += amount
            else:
                employer_share += amount
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    component.kind == component.Kind.EMPLOYER_SHARE,
                    {
                        "method": component.method,
                        "taxable_base_before_employee_insurance": str(taxable_base_before_employee_insurance),
                        "taxable_base": str(taxable_base),
                        "insurance_base": str(insurance_base),
                    },
                )
            )
        installments = (
            LoanInstallment.objects.none()
            if unpaid_leave_active
            else LoanInstallment.objects.filter(
                loan__employee=employee,
                loan__status=EmployeeLoan.Status.ACTIVE,
                due_date__range=(cycle.period_start, cycle.period_end),
                status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL),
            ).select_related("loan")
        )
        for installment in installments:
            remaining = money(installment.amount - installment.paid_amount)
            if remaining > 0:
                deductions += remaining
                lines.append(
                    (
                        None,
                        f"LOAN-{installment.loan_id}-{installment.pk}",
                        f"قسط سلفة {installment.loan.reference}",
                        "deduction",
                        remaining,
                        False,
                        {
                            "loan_id": installment.loan_id,
                            "installment_id": installment.pk,
                            "due_date": installment.due_date.isoformat(),
                        },
                    )
                )
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=employee,
            basic_salary_snapshot=effective_basic_salary,
            earnings_total=money(earnings),
            employee_deductions_total=money(deductions),
            employer_share_total=money(employer_share),
            net_pay=money(earnings - deductions),
            company_cost=money(earnings + employer_share),
            calculation_snapshot={
                "period_start": cycle.period_start.isoformat(),
                "period_end": cycle.period_end.isoformat(),
                "country": cycle.company.country,
                "rule_set_id": cycle.rule_set_id,
                "basic_salary": str(effective_basic_salary),
                "payable_days": str(payable_days),
            },
        )
        for component, code, name, kind, amount, display_only, snapshot in lines:
            PayrollResultLine.objects.create(
                result=result,
                component=component,
                code_snapshot=code,
                name_snapshot=name,
                kind_snapshot=kind,
                amount=amount,
                display_only=display_only,
                calculation_snapshot=snapshot,
            )
        if employer_share:
            PayrollResultLine.objects.create(
                result=result,
                code_snapshot="EMPLOYER_SHARE_DISPLAY",
                name_snapshot="حصة صاحب العمل - إضافة للعرض",
                kind_snapshot="earning",
                amount=money(employer_share),
                display_only=True,
                calculation_snapshot={"paired_display_line": "EMPLOYER_SHARE_OFFSET"},
            )
            PayrollResultLine.objects.create(
                result=result,
                code_snapshot="EMPLOYER_SHARE_OFFSET",
                name_snapshot="حصة صاحب العمل - تسوية عرضية",
                kind_snapshot="deduction",
                amount=money(employer_share),
                display_only=True,
                calculation_snapshot={
                    "paired_display_line": "EMPLOYER_SHARE_DISPLAY",
                    "excluded_from_net": True,
                },
            )
        totals["earnings"] += earnings
        totals["employee_deductions"] += deductions
        totals["employer_share"] += employer_share
        totals["net"] += earnings - deductions
        totals["company_cost"] += earnings + employer_share
    cycle.status = PayrollCycle.Status.CALCULATED
    cycle.calculated_by = actor
    cycle.calculated_at = timezone.now()
    cycle.reviewed_by = None
    cycle.reviewed_at = None
    cycle.save(
        update_fields=(
            "status",
            "calculated_by",
            "calculated_at",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        )
    )
    return {
        "cycle_id": cycle.pk,
        "employee_count": len(employees),
        **{key: str(money(value)) for key, value in totals.items()},
    }


@transaction.atomic
def send_cycle_to_review(cycle_id, actor=None):
    """إرسال الدورة المحسوبة للمراجعة."""
    cycle = PayrollCycle.objects.select_for_update().get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.CALCULATED:
        raise ValidationError("لا يمكن إرسال دورة للمراجعة قبل احتسابها.")
    cycle.status = PayrollCycle.Status.REVIEW
    cycle.reviewed_by = actor
    cycle.reviewed_at = timezone.now()
    cycle.save(update_fields=("status", "reviewed_by", "reviewed_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="submit",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
        details={"status": "REVIEW"},
    )
    return cycle


@transaction.atomic
def approve_cycle(cycle_id, actor=None):
    """اعتماد الدورة بعد الاحتساب/المراجعة — لا تعديل بعدها إلا بعكس الترحيل."""
    cycle = PayrollCycle.objects.select_for_update().get(pk=cycle_id)
    if cycle.status not in (PayrollCycle.Status.CALCULATED, PayrollCycle.Status.REVIEW):
        raise ValidationError("لا يمكن اعتماد دورة لم تُحتسب بعد.")
    if not cycle.results.exists():
        raise ValidationError("لا توجد نتائج احتساب لاعتمادها.")
    cycle.status = PayrollCycle.Status.APPROVED
    cycle.approved_by = actor
    cycle.approved_at = timezone.now()
    cycle.save(update_fields=("status", "approved_by", "approved_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="approve",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
    )
    return cycle


def _payroll_accounts(company):
    """حسابات المرتبات — تُنشأ إن لم توجد (لشركات أُنشئت قبل إضافتها)."""
    return {
        "expense": get_or_create_account(company, "6200"),
        "payable": get_or_create_account(company, "2200"),
        "tax_payable": get_or_create_account(company, "2110"),
        "insurance_payable": get_or_create_account(company, "2210"),
        "employer_insurance_expense": get_or_create_account(company, "6210"),
        "loan_receivable": get_or_create_account(company, "1150"),
    }


@transaction.atomic
def post_payroll_cycle(cycle_id, actor=None):
    """ترحيل استحقاق دورة المرتبات: قيد لكل فرع عبر post_journal."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.APPROVED:
        raise ValidationError("يجب اعتماد دورة المرتبات قبل الترحيل المحاسبي.")
    already_posted = cycle.postings.filter(journal_entry__status=JournalEntry.Status.POSTED)
    if already_posted.exists():
        raise ValidationError("تم ترحيل هذه الدورة من قبل.")
    if not cycle.results.exists():
        raise ValidationError("لا توجد نتائج احتساب لترحيلها.")
    accounts = _payroll_accounts(cycle.company)
    branch_ids = list(cycle.results.values_list("employee__branch_id", flat=True).distinct())
    if not branch_ids or None in branch_ids:
        raise ValidationError("يجب إسناد كل موظفي دورة المرتبات إلى فرع قبل الترحيل.")
    posted = []
    for branch_id in branch_ids:
        results = (
            cycle.results.filter(employee__branch_id=branch_id)
            .select_related("employee")
            .prefetch_related("lines__component")
        )
        lines = []
        for result in results:
            if result.net_pay < 0:
                raise ValidationError(f"صافي المرتب سالب للموظف {result.employee.code}؛ راجع الاستقطاعات.")
            for line in result.lines.all():
                component = line.component
                if line.code_snapshot in ("EMPLOYER_SHARE_DISPLAY", "EMPLOYER_SHARE_OFFSET"):
                    continue
                if line.kind_snapshot == "earning" and not line.display_only:
                    account = (
                        component.expense_account if component and component.expense_account_id else accounts["expense"]
                    )
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": line.amount,
                                "credit": Decimal("0"),
                                "description": line.name_snapshot,
                            }
                        )
                elif line.kind_snapshot == "employer_share" and line.display_only:
                    if component and component.method == (component.Method.EMPLOYER_INSURANCE):
                        expense = component.expense_account or accounts["employer_insurance_expense"]
                        payable = component.payable_account or accounts["insurance_payable"]
                    else:
                        expense = (component.expense_account if component else None) or accounts[
                            "employer_insurance_expense"
                        ]
                        payable = (component.payable_account if component else None) or accounts["insurance_payable"]
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": expense,
                                "debit": line.amount,
                                "credit": Decimal("0"),
                                "description": line.name_snapshot,
                            }
                        )
                        lines.append(
                            {
                                "account": payable,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                            }
                        )
                elif line.kind_snapshot == "deduction" and not line.display_only:
                    if line.code_snapshot.startswith("LOAN-"):
                        installment_id = line.calculation_snapshot.get("installment_id")
                        installment = LoanInstallment.objects.select_related("loan", "loan__receivable_account").get(
                            pk=installment_id
                        )
                        account = installment.loan.receivable_account or accounts["loan_receivable"]
                    elif component and component.method == component.Method.EMPLOYEE_INSURANCE:
                        account = component.payable_account or accounts["insurance_payable"]
                    elif component and component.method == component.Method.PROGRESSIVE_TAX:
                        account = component.payable_account or accounts["tax_payable"]
                    else:
                        account = component.payable_account if component else None
                        if account is None:
                            raise ValidationError(
                                f"عنصر الاستقطاع {line.name_snapshot} بلا حساب مستحقات؛ اربطه بحساب قبل الترحيل."
                            )
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                            }
                        )
            if result.net_pay > 0:
                lines.append(
                    {
                        "account": accounts["payable"],
                        "debit": Decimal("0"),
                        "credit": result.net_pay,
                        "description": f"صافي مرتب {result.employee.full_name_ar}",
                    }
                )
        if len(lines) < 2:
            raise ValidationError("لا توجد بنود محاسبية كافية لترحيل هذه الدورة.")
        entry = post_journal(
            company=cycle.company,
            entry_date=cycle.period_end,
            description=(f"استحقاق مرتبات الفترة {cycle.period_start} إلى {cycle.period_end}"),
            lines=lines,
            source_type="payroll",
            source_id=str(cycle.pk),
            created_by=actor,
        )
        from core.models import Branch

        branch = Branch.objects.get(pk=branch_id, company=cycle.company)
        PayrollPosting.objects.create(cycle=cycle, branch=branch, journal_entry=entry)
        posted.append(
            {
                "branch_id": branch.pk,
                "branch_name": branch.name,
                "journal_entry_id": entry.pk,
                "entry_number": entry.number,
            }
        )
    cycle.journal_entry = JournalEntry.objects.get(pk=posted[0]["journal_entry_id"])
    cycle.status = PayrollCycle.Status.POSTED
    cycle.posted_by = actor
    cycle.posted_at = timezone.now()
    cycle.save(update_fields=("journal_entry", "status", "posted_by", "posted_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="post",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
    )
    return {"cycle_id": cycle.pk, "status": cycle.status, "postings": posted}


@transaction.atomic
def pay_payroll_cycle(cycle_id, treasury_account_id, actor=None):
    """صرف صافي مرتبات الدورة من الخزينة — يرفض إن لم يكفِ الرصيد."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.POSTED:
        raise ValidationError("يجب ترحيل استحقاق المرتبات محاسبيًا قبل الصرف.")
    postings = list(cycle.postings.select_related("branch").order_by("branch__name"))
    if not postings or any(item.payment_treasury_transaction_id for item in postings):
        raise ValidationError("لا توجد قيود مرتبات جاهزة للصرف أو تم الصرف من قبل.")
    try:
        treasury_account = TreasuryAccount.objects.select_for_update().get(pk=treasury_account_id)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        raise ValidationError("حساب الخزينة المحدد غير موجود أو أن رقمه غير صالح.") from None
    if treasury_account.company_id != cycle.company_id or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    accounts = _payroll_accounts(cycle.company)
    paid = []
    for posting in postings:
        results = cycle.results.filter(employee__branch_id=posting.branch_id)
        amount = money(sum((row.net_pay for row in results), Decimal("0")))
        if amount <= 0:
            raise ValidationError(f"صافي الصرف لفرع {posting.branch.name} غير موجب.")
        txn = post_treasury_transaction(
            company=cycle.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=amount,
            transaction_date=cycle.payment_date,
            description=f"صرف مرتبات دورة {cycle.pk} — {posting.branch.name}",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        posting.payment_treasury_transaction = txn
        posting.payment_journal_entry = txn.journal_entry
        posting.save(update_fields=("payment_treasury_transaction", "payment_journal_entry"))
        for result in results.prefetch_related("lines"):
            for line in result.lines.filter(
                code_snapshot__startswith="LOAN-",
                kind_snapshot="deduction",
                display_only=False,
            ):
                installment_id = line.calculation_snapshot.get("installment_id")
                installment = LoanInstallment.objects.select_for_update().select_related("loan").get(pk=installment_id)
                remaining = money(installment.amount - installment.paid_amount)
                if line.amount > remaining:
                    raise ValidationError("قيمة قسط السلفة المرحّل تتجاوز الرصيد المستحق.")
                installment.paid_amount = money(installment.paid_amount + line.amount)
                installment.status = (
                    LoanInstallment.Status.PAID
                    if installment.paid_amount >= installment.amount
                    else LoanInstallment.Status.PARTIAL
                )
                installment.paid_date = (
                    cycle.payment_date if installment.status == LoanInstallment.Status.PAID else None
                )
                installment.payroll_cycle = cycle
                installment.save(update_fields=("paid_amount", "paid_date", "status", "payroll_cycle"))
                loan = installment.loan
                loan.outstanding_balance = max(
                    Decimal("0"),
                    money(loan.outstanding_balance - line.amount),
                )
                if loan.outstanding_balance == 0:
                    loan.status = EmployeeLoan.Status.SETTLED
                loan.save(update_fields=("outstanding_balance", "status"))
        paid.append(
            {
                "branch_id": posting.branch_id,
                "branch_name": posting.branch.name,
                "treasury_transaction_id": txn.pk,
                "journal_entry_id": txn.journal_entry_id,
                "amount": str(amount),
            }
        )
    cycle.status = PayrollCycle.Status.PAID
    cycle.paid_by = actor
    cycle.paid_at = timezone.now()
    cycle.save(update_fields=("status", "paid_by", "paid_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="post",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — صرف",
        details={"payments": len(paid)},
    )
    return {"cycle_id": cycle.pk, "status": cycle.status, "payments": paid}


@transaction.atomic
def reverse_payroll_payment(cycle_id, actor=None):
    """عكس صرف المرتبات: حركة خزينة عكسية (قبض) تعيد الصافي للخزينة
    ولالتزام المرتبات، مع ردّ أقساط السلف المسددة — بلا حذف."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.PAID:
        raise ValidationError("لا يوجد صرف منشور لعكسه في هذه الدورة.")
    postings = list(cycle.postings.select_related("branch").order_by("branch__name"))
    if not postings or any(not item.payment_treasury_transaction_id for item in postings):
        raise ValidationError("مستندات الصرف غير مكتملة لكل الفروع.")
    accounts = _payroll_accounts(cycle.company)
    reversed_items = []
    for posting in postings:
        txn = TreasuryTransaction.objects.select_for_update().get(pk=posting.payment_treasury_transaction_id)
        if txn.journal_entry.status != JournalEntry.Status.POSTED:
            raise ValidationError("مستند الصرف مرتبط بقيد غير مرحّل؛ راجع المستندات.")
        counter = post_treasury_transaction(
            company=cycle.company,
            treasury_account=txn.treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=txn.amount,
            transaction_date=timezone.now().date(),
            description=f"عكس صرف مرتبات دورة {cycle.pk} — {posting.branch.name}",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        posting.payment_reversal_transaction = counter
        posting.save(update_fields=("payment_reversal_transaction",))
        for result in cycle.results.filter(employee__branch_id=posting.branch_id).prefetch_related("lines"):
            for line in result.lines.filter(
                code_snapshot__startswith="LOAN-",
                kind_snapshot="deduction",
                display_only=False,
            ):
                installment_id = line.calculation_snapshot.get("installment_id")
                installment = LoanInstallment.objects.select_for_update().select_related("loan").get(pk=installment_id)
                installment.paid_amount = money(max(Decimal("0"), installment.paid_amount - line.amount))
                installment.status = (
                    LoanInstallment.Status.PAID
                    if installment.paid_amount >= installment.amount
                    else LoanInstallment.Status.DUE
                    if installment.paid_amount == 0
                    else LoanInstallment.Status.PARTIAL
                )
                installment.paid_date = None
                installment.payroll_cycle = None
                installment.save(update_fields=("paid_amount", "paid_date", "status", "payroll_cycle"))
                loan = installment.loan
                loan.outstanding_balance = money(loan.outstanding_balance + line.amount)
                if loan.status == EmployeeLoan.Status.SETTLED:
                    loan.status = EmployeeLoan.Status.ACTIVE
                loan.save(update_fields=("outstanding_balance", "status"))
        reversed_items.append(
            {
                "branch_id": posting.branch_id,
                "reversal_transaction_id": counter.pk,
                "amount": str(txn.amount),
            }
        )
    cycle.status = PayrollCycle.Status.POSTED
    cycle.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="reverse",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — عكس الصرف",
    )
    return {
        "cycle_id": cycle.pk,
        "status": cycle.status,
        "reversals": reversed_items,
    }


@transaction.atomic
def reverse_payroll_posting(cycle_id, actor=None):
    """عكس ترحيل الاستحقاق: قيد عكسي لكل قيد فرع — الدورة تعود معتمدة
    ويمكن إعادة ترحيلها. لا يُسمح به بعد الصرف (اعكس الصرف أولًا)."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.POSTED:
        raise ValidationError("لا يوجد ترحيل منشور لعكسه في هذه الدورة.")
    postings = list(cycle.postings.select_related("journal_entry"))
    if not postings:
        raise ValidationError("لا توجد قيود ترحيل لهذه الدورة.")
    reversed_items = []
    for posting in postings:
        entry = posting.journal_entry
        if entry.status != JournalEntry.Status.POSTED:
            continue
        reversal = reverse_journal(entry, created_by=actor)
        reversed_items.append(
            {
                "branch_id": posting.branch_id,
                "journal_entry_id": entry.pk,
                "reversal_entry_id": reversal.pk,
            }
        )
    cycle.journal_entry = None
    cycle.status = PayrollCycle.Status.APPROVED
    cycle.posted_by = None
    cycle.posted_at = None
    cycle.save(update_fields=("journal_entry", "status", "posted_by", "posted_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="reverse",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — عكس الترحيل",
    )
    return {
        "cycle_id": cycle.pk,
        "status": cycle.status,
        "reversals": reversed_items,
    }


def available_liability_balance(company):
    """الرصيد المستحق من التزامات المرتبات (حساب 2200) — من القيود
    الفعّالة فقط (مرحّلة + معكوسة يلغيها قيد العكس)."""
    account = get_or_create_account(company, "2200")
    from accounting.models import JournalLine

    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=account,
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


@transaction.atomic
def settle_payroll_liability(
    *, company, treasury_account, amount, settlement_date, cycle=None, description="", created_by=None
):
    """تسوية جزء من التزام المرتبات: مدين 2200 / دائن الخزينة.

    يرفض إن تجاوز المبلغ الرصيد المستحق أو رصيد الخزينة.
    """
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
    available = available_liability_balance(company)
    if amount > available:
        raise ValidationError(f"مبلغ التسوية ({amount}) يتجاوز التزام المرتبات المستحق ({available}).")
    if treasury_account.company_id != company.pk or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    accounts = _payroll_accounts(company)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=settlement_date,
        description=description or "تسوية التزام مرتبات",
        counterpart_account=accounts["payable"],
        created_by=created_by,
    )
    settlement = PayrollLiabilitySettlement.objects.create(
        company=company,
        cycle=cycle,
        treasury_account=treasury_account,
        amount=amount,
        settlement_date=settlement_date,
        description=description or "تسوية التزام مرتبات",
        treasury_transaction=txn,
    )
    log_action(
        user=created_by,
        company=company,
        action="post",
        resource_type="payroll_settlement",
        object_id=settlement.pk,
        label=f"تسوية {settlement.pk}",
        details={"amount": str(amount)},
    )
    return settlement


@transaction.atomic
def reverse_liability_settlement(settlement_id, actor=None):
    """عكس تسوية التزام: حركة خزينة عكسية (قبض) تعيد المبلغ للالتزام."""
    # of=("self",): القفل على صف التسوية فقط — treasury_transaction
    # رابط اختياري (LEFT JOIN) وPostgreSQL يرفض FOR UPDATE عليه.
    settlement = (
        PayrollLiabilitySettlement.objects.select_for_update(of=("self",))
        .select_related("company", "treasury_transaction")
        .get(pk=settlement_id)
    )
    if settlement.status != PayrollLiabilitySettlement.Status.POSTED:
        raise ValidationError("هذه التسوية معكوسة بالفعل.")
    txn = settlement.treasury_transaction
    if txn is None or txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("التسوية بلا حركة خزينة مرحّلة؛ راجع المستندات.")
    accounts = _payroll_accounts(settlement.company)
    counter = post_treasury_transaction(
        company=settlement.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=timezone.now().date(),
        description=f"عكس تسوية التزام مرتبات {settlement.pk}",
        counterpart_account=accounts["payable"],
        created_by=actor,
    )
    settlement.reversal_transaction = counter
    settlement.status = PayrollLiabilitySettlement.Status.REVERSED
    settlement.save(update_fields=("reversal_transaction", "status"))
    log_action(
        user=actor,
        company=settlement.company,
        action="reverse",
        resource_type="payroll_settlement",
        object_id=settlement.pk,
        label=f"تسوية {settlement.pk}",
    )
    return settlement


# ---------------------------------------------------------------- بذرة افتراضية


def seed_egypt_tax_table():
    """بذرة جدول ضريبة الدخل المصري (قانون 7/2024) — إصدار واحد سارٍ
    من 2024-03-01 بلا نهاية. تُستدعى من هجرة بيانات؛ آمنة عند إعادة التشغيل."""
    table, _ = TaxTable.objects.get_or_create(
        code="EG_INCOME_TAX",
        defaults={
            "country": "EG",
            "name_ar": "ضريبة الدخل — قانون 7 لسنة 2024",
            "law_reference": "قانون 7 لسنة 2024",
        },
    )
    version, created = TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=EGYPT_LAW_7_2024_VALID_FROM,
        defaults={
            "valid_to": None,
            "annual_personal_exemption": EGYPT_LAW_7_2024_EXEMPTION,
            "bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
        },
    )
    return table, version, created


def seed_default_ruleset(company):
    """مجموعة قواعد افتراضية للشركة من حزمة بلدها (تأمينات فقط؛
    الضريبة تأتي من جدولها المؤرخ، لا من هنا)."""
    pack = get_tax_pack(company.country)
    existing = PayrollRuleSet.objects.filter(
        company=company,
        country=company.country,
        is_active=True,
        effective_to__isnull=True,
    ).first()
    if existing:
        return existing, False
    ruleset = PayrollRuleSet.objects.create(
        company=company,
        country=company.country,
        name=f"قواعد افتراضية — {pack['name_ar']}",
        effective_from=date.today(),
        effective_to=None,
        configuration={"insurance": dict(pack["insurance"])}
        if company.country == "EG"
        else {
            "insurance": dict(pack["insurance"]),
            "insurance_expat": dict(pack["insurance_expat"]),
        },
        retirement_age=60,
        is_active=True,
    )
    return ruleset, True


def seed_default_components(company):
    """العناصر القانونية الافتراضية: ضريبة (مصر فقط) + تأمينات موظف
    وصاحب عمل — بحساباتها المحاسبية."""
    accounts = _payroll_accounts(company)
    created = []
    specs = []
    if company.country != "SA":
        specs.append(
            (
                "TAX",
                "ضريبة كسب العمل",
                PayrollComponent.Kind.DEDUCTION,
                PayrollComponent.Method.PROGRESSIVE_TAX,
                accounts["tax_payable"],
                None,
            )
        )
    specs.extend(
        [
            (
                "INS-EMP",
                "اشتراكات التأمينات — الموظف",
                PayrollComponent.Kind.DEDUCTION,
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                accounts["insurance_payable"],
                None,
            ),
            (
                "INS-EMPR",
                "اشتراكات التأمينات — صاحب العمل",
                PayrollComponent.Kind.EMPLOYER_SHARE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
                accounts["insurance_payable"],
                accounts["employer_insurance_expense"],
            ),
        ]
    )
    for code, name, kind, method, payable, expense in specs:
        component, was_created = PayrollComponent.objects.get_or_create(
            company=company,
            code=code,
            defaults={
                "name_ar": name,
                "kind": kind,
                "method": method,
                "default_value": Decimal("0"),
                "payable_account": payable,
                "expense_account": expense,
            },
        )
        if was_created:
            created.append(component)
    return created


def assign_default_components(employee):
    """إسناد العناصر القانونية لموظف جديد (ضريبة + تأمينات إن كان مؤمّنًا)."""

    components = PayrollComponent.objects.filter(
        company=employee.company,
        is_active=True,
        code__in=("TAX", "INS-EMP", "INS-EMPR"),
    )
    assigned = []
    for component in components:
        if (
            component.method
            in (
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
            )
            and not employee.is_insured
        ):
            continue
        obj, created = EmployeeComponent.objects.get_or_create(
            employee=employee,
            component=component,
            effective_from=employee.hire_date,
            defaults={"value": None, "is_active": True},
        )
        if created:
            assigned.append(obj)
    return assigned


def seed_company_hr_defaults(company):
    """بذرة HR الكاملة لشركة جديدة: جدول الضريبة + قواعد + عناصر."""
    seed_egypt_tax_table()
    ruleset, _ = seed_default_ruleset(company)
    seed_default_components(company)
    return ruleset


@transaction.atomic
def change_employee_salary(employee, new_salary, effective_date, change_type, reason="", actor=None):
    """تغيير الراتب الأساسي عبر سجل تاريخي — الطريق الوحيد المعتمد."""
    new_salary = Decimal(str(new_salary))
    if new_salary < 0:
        raise ValidationError("الراتب الجديد لا يمكن أن يكون سالبًا.")
    from .models import EmployeeSalaryHistory

    history = EmployeeSalaryHistory.objects.create(
        employee=employee,
        effective_date=effective_date,
        previous_salary=employee.basic_salary,
        new_salary=new_salary,
        change_type=change_type,
        reason=reason,
        changed_by=actor,
    )
    employee._salary_history_update = True
    employee.basic_salary = new_salary
    employee.save(update_fields=["basic_salary", "updated_at"])
    return history


@transaction.atomic
def disburse_loan(loan, treasury_account, actor=None):
    """صرف سلفة من الخزينة: مدين 1150 / دائن الخزينة + إنشاء الأقساط."""
    if loan.disbursement_transaction_id:
        raise ValidationError("تم صرف هذه السلفة من قبل.")
    accounts = _payroll_accounts(loan.company)
    receivable = loan.receivable_account or accounts["loan_receivable"]
    txn = post_treasury_transaction(
        company=loan.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=loan.principal,
        transaction_date=loan.issue_date,
        description=f"صرف سلفة {loan.reference} — {loan.employee.full_name_ar}",
        counterpart_account=receivable,
        created_by=actor,
    )
    loan.disbursement_transaction = txn
    loan.disbursed_at = timezone.now()
    loan.disbursed_by = actor
    loan.outstanding_balance = loan.principal
    loan.save(
        update_fields=(
            "disbursement_transaction",
            "disbursed_at",
            "disbursed_by",
            "outstanding_balance",
        )
    )
    installment_amount = money(loan.installment_amount)
    due = loan.issue_date
    created = []
    for _ in range(loan.installment_count):
        created.append(
            LoanInstallment.objects.create(
                loan=loan,
                due_date=due,
                amount=installment_amount,
            )
        )
        # القسط التالي بعد شهر — أول الشهر التالي لتاريخ الاستحقاق.
        if due.month == 12:
            due = due.replace(year=due.year + 1, month=1)
        else:
            due = due.replace(month=due.month + 1)
    return txn, created


# ------------------------------------------------------- رصيد الإجازات ونهاية الخدمة
def leave_policy_for(company):
    """سياسة الإجازات للشركة (تُنشأ بالافتراضيات عند الحاجة)."""
    from .models import LeavePolicy

    policy, _ = LeavePolicy.objects.get_or_create(company=company)
    return policy


def leave_balance(employee, year=None):
    """رصيد إجازات الموظف في سنة: الاستحقاق − المعتمد، لكل نوع.

    المعتمد = مجموع أيام طلبات الإجازة المعتمدة في السنة (حسب النوع).
    الطلبات قيد المراجعة والمرفوضة لا تُخصم.
    """
    from .models import LeaveRequest

    year = year or date.today().year
    policy = leave_policy_for(employee.company)
    used = {
        row["kind"]: row["total"] or Decimal("0")
        for row in LeaveRequest.objects.filter(
            employee=employee,
            status=LeaveRequest.Status.APPROVED,
            start_date__year=year,
        )
        .values("kind")
        .annotate(total=Sum("days"))
    }
    result = {}
    for kind, entitlement in (
        ("annual", policy.annual_days),
        ("sick", policy.sick_days),
        ("emergency", policy.emergency_days),
    ):
        used_days = used.get(kind, Decimal("0"))
        # تطبيع لرقمين عشريين دائمًا: قيمة الاستحقاق تأتي int (21) عند
        # إنشاء السياسة في الذاكرة أول مرة، وDecimal (21.00) بعد قراءتها
        # من قاعدة البيانات — والواجهة يجب أن تعيد الشكل نفسه دائمًا.
        entitlement = Decimal(str(entitlement)).quantize(Decimal("0.01"))
        used_days = Decimal(str(used_days)).quantize(Decimal("0.01"))
        result[kind] = {
            "entitlement": str(entitlement),
            "used": str(used_days),
            "remaining": str(max(Decimal("0"), entitlement - used_days)),
        }
    return {"employee": employee.pk, "year": year, "balances": result}


def end_of_service_amount(employee, end_date=None) -> dict:
    """مكافأة نهاية الخدمة — نصف شهر عن كل سنة من أول 5 سنوات، ثم شهر
    كامل عن كل سنة بعدها، على آخر راتب أساسي.

    القاعدة واحدة في مصر والسعودية (قانون العمل في البلدين). الخدمة
    أقل من سنة: لا مكافأة. الأجزاء الكسرية من السنة تُحسب تناسبيًا.
    سجل فقط — لا ترحّل قيدًا ولا تصرف تلقائيًا.
    """
    end_date = end_date or date.today()
    hire = employee.hire_date
    if end_date < hire:
        raise ValueError("تاريخ نهاية الخدمة يسبق تاريخ التعيين.")
    # سنوات كاملة بالتقويم أولًا (حتى يكون التعيين قبل 5 سنوات تمامًا
    # = 5.0 سنوات لا 4.999)، ثم الكسر المتبقي تناسبيًا على 365.25 يوم.
    full_years = end_date.year - hire.year - ((end_date.month, end_date.day) < (hire.month, hire.day))
    try:
        anniversary = hire.replace(year=hire.year + full_years)
    except ValueError:  # 29 فبراير في سنة غير كبيسة
        anniversary = hire.replace(year=hire.year + full_years, day=28)
    remaining_days = (end_date - anniversary).days
    years = Decimal(full_years) + Decimal(remaining_days) / Decimal("365.25")
    if years < 1:
        months = Decimal("0")
    else:
        first_five = min(years, Decimal("5"))
        beyond = max(years - Decimal("5"), Decimal("0"))
        months = first_five * Decimal("0.5") + beyond * Decimal("1")
    salary = Decimal(str(employee.basic_salary or "0"))
    amount = (salary * months).quantize(Decimal("0.01"))
    return {
        "employee": employee.pk,
        "hire_date": str(hire),
        "end_date": str(end_date),
        "years_of_service": str(years.quantize(Decimal("0.01"))),
        "months_due": str(months.quantize(Decimal("0.01"))),
        "basic_salary": str(salary),
        "amount": str(amount),
    }
