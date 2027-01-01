"""ورقة دورة حياة الموظف للطباعة.

قرار أحمد (٢٦ ديسمبر ٢٠٢٦): ورقة رسمية واحدة تُطبع من كارت الموظف وتحكي
حياته بالتواريخ — التعيين، كل تعديل على الأساسي، كل تعديل على الأجر
التأميني، الاشتراك والإيقاف، البنود المسندة وفترات سريانها، الترقية أو
تغيير الوظيفة/الفرع، وإنهاء الخدمة ومستحقاته.

المبدأ: **الأرقام من السجلات المؤرخة، لا من الحالة الحالية.** الجدول
الزمني يُبنى من:
- `EmployeeSalaryHistory` (الأساسي وتاريخ كل تعديل),
- `EmployeeInsuranceEvent` (الأجر التأميني والاشتراك/الإيقاف),
- `EmployeeComponent` (تاريخ الإسناد وتاريخ الإيقاف) + سجل التدقيق
  لتعديلات المبلغ (قديم ← جديد بتاريخه),
- `AuditLog` لتغييرات ملف الموظف نفسه (الوظيفة، الإدارة، الفرع، نوع العقد،
  الحالة، تاريخ انتهاء الخدمة),
- `EndOfServiceSettlement` للإنهاء ومستحقاته.

سطر بلا تاريخ لا يُخترع له تاريخ: يظهر بالتاريخ المعروف أو يُطبع «—».
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from audit.models import AuditLog
from core.clock import today as clock_today
from core.models import Branch

from .models import (
    Department,
    Employee,
    EmployeeComponent,
    EmployeeInsuranceEvent,
    EmployeeSalaryHistory,
    EndOfServiceSettlement,
    JobPosition,
)
from .payslips import fmt_date, fmt_money
from printing.documents import logo_data_uri

# حقول ملف الموظف التي تُقرأ من سجل التدقيق: تغييرها حدث في دورة الحياة.
EMPLOYEE_FIELD_LABELS = {
    "position": "الوظيفة",
    "department": "الإدارة",
    "branch": "الفرع",
    "contract_type": "نوع العقد",
    "status": "الحالة",
    "employment_status": "الموقف الوظيفي",
    "termination_date": "تاريخ انتهاء الخدمة",
    "hire_date": "تاريخ التعيين",
    "basic_salary": "الراتب الأساسي",
}

INSURANCE_KIND_LABELS = {
    EmployeeInsuranceEvent.Action.ENROLL: "اشتراك تأميني",
    EmployeeInsuranceEvent.Action.WAGE_CHANGE: "تعديل أجر تأميني",
    EmployeeInsuranceEvent.Action.SUSPEND: "إيقاف تأميني",
    EmployeeInsuranceEvent.Action.RESUME: "استئناف تأميني",
    EmployeeInsuranceEvent.Action.TERMINATE: "إنهاء اشتراك تأميني",
}

COMPONENT_KIND_LABELS = {
    "earning": "استحقاق",
    "deduction": "استقطاع",
    "employer_share": "حصة صاحب العمل",
}


def _user_name(user):
    if user is None:
        return "—"
    return getattr(user, "full_name_ar", "") or user.get_full_name() or user.get_username()


def _resolved_names(model, ids):
    """معرّفات ← أسماء، لصف واحد من سجل التدقيق بلا استعلام لكل تغيير."""
    ids = {value for value in ids if value not in (None, "")}
    if not ids:
        return {}
    field = "name_ar" if model is Department or model is JobPosition else "name"
    return {str(pk): name for pk, name in model.objects.filter(pk__in=ids).values_list("pk", field)}


def _display_change_value(field, value, names):
    if value in (None, ""):
        return "—"
    if field == "status":
        return dict(Employee.Status.choices).get(value, str(value))
    if field == "employment_status":
        return dict(Employee.EmploymentStatus.choices).get(value, str(value))
    if field == "contract_type":
        return dict(Employee.ContractType.choices).get(value, str(value))
    if field == "basic_salary":
        return fmt_money(value)
    if field in ("termination_date", "hire_date"):
        return str(value)
    return names.get(str(value), str(value))


def _component_timeline(employee):
    """إسناد/إيقاف/تعديل مبلغ كل بند — بتاريخه ومن فعله."""
    rows = []
    assignments = list(
        EmployeeComponent.objects.filter(employee=employee)
        .select_related("component", "created_by", "deactivated_by")
        .order_by("effective_from", "id")
    )
    for assignment in assignments:
        component = assignment.component
        kind = COMPONENT_KIND_LABELS.get(component.kind, component.kind)
        amount = fmt_money(assignment.value) if assignment.value is not None else "بالقواعد"
        # تاريخ الحدث هو تاريخ **سريان** البند لا يوم تسجيله في البرنامج:
        # ورقة رسمية يجب أن تضع الإسناد في مكانه على الخط الزمني، ويوم
        # الإدخال يُذكر في الملاحظات للتوثيق.
        notes = f"سارٍ من {fmt_date(assignment.effective_from)}"
        if assignment.effective_to:
            notes += f" حتى {fmt_date(assignment.effective_to)}"
        if assignment.created_at:
            notes += f" · سُجّل في {fmt_date(timezone.localtime(assignment.created_at).date())}"
        rows.append(
            {
                "date": assignment.effective_from,
                "kind": "إسناد بند",
                "item": f"{component.name_ar} ({kind})",
                "old": "—",
                "new": amount,
                "by": _user_name(assignment.created_by),
                "notes": notes,
            }
        )
        if assignment.deactivated_at:
            rows.append(
                {
                    "date": timezone.localtime(assignment.deactivated_at).date(),
                    "kind": "إيقاف بند",
                    "item": f"{component.name_ar} ({kind})",
                    "old": amount,
                    "new": "موقوف",
                    "by": _user_name(assignment.deactivated_by),
                    "notes": "أُوقف عند الموظف ده وحده",
                }
            )
    # تعديل المبلغ يُقرأ من سجل التدقيق: EmployeeComponent لا يحفظ تاريخ
    # آخر تعديل، والتدقيق يحفظ قديم ← جديد لكل تغيير.
    by_pk = {row.pk: row for row in assignments}
    for entry in AuditLog.objects.filter(
        company_id=employee.company_id,
        resource_type="employee_component",
        action="update",
        object_id__in=[row.pk for row in assignments],
    ).select_related("user"):
        assignment = by_pk.get(entry.object_id)
        if assignment is None:
            continue
        for change in (entry.details or {}).get("changes", []):
            if change.get("field") != "value":
                continue
            rows.append(
                {
                    "date": timezone.localtime(entry.created_at).date(),
                    "kind": "تعديل مبلغ بند",
                    "item": assignment.component.name_ar,
                    "old": fmt_money(change.get("old")) if change.get("old") not in (None, "") else "—",
                    "new": fmt_money(change.get("new")) if change.get("new") not in (None, "") else "—",
                    "by": _user_name(entry.user),
                    "notes": "للموظف ده لوحده",
                }
            )
    return rows


def _employee_file_timeline(employee):
    """تغييرات ملف الموظف (وظيفة/إدارة/فرع/عقد/حالة/إنهاء) من سجل التدقيق."""
    entries = list(
        AuditLog.objects.filter(
            company_id=employee.company_id,
            resource_type="employee",
            action="update",
            object_id=employee.pk,
        ).select_related("user")
    )
    wanted = {key: [] for key in EMPLOYEE_FIELD_LABELS}
    for entry in entries:
        for change in (entry.details or {}).get("changes", []):
            field = change.get("field")
            if field in wanted:
                wanted[field].append((entry, change))
    names = {}
    for field, items in wanted.items():
        if not items:
            continue
        model = {"branch": Branch, "department": Department, "position": JobPosition}.get(field)
        if model is not None:
            values = [change.get("old") for _entry, change in items] + [change.get("new") for _entry, change in items]
            names[field] = _resolved_names(model, values)
    rows = []
    for field, items in wanted.items():
        for entry, change in items:
            rows.append(
                {
                    "date": timezone.localtime(entry.created_at).date(),
                    "kind": "تغيير في الملف",
                    "item": EMPLOYEE_FIELD_LABELS[field],
                    "old": _display_change_value(field, change.get("old"), names.get(field, {})),
                    "new": _display_change_value(field, change.get("new"), names.get(field, {})),
                    "by": _user_name(entry.user),
                    "notes": "",
                }
            )
    return rows


def _summary(employee):
    """ملخص الورقة: الأساسي والبدلات والاستقطاعات المحددة والأجر التأميني.

    المبالغ هنا **القيم المحددة على البنود**، لا نتيجة دورة مرتبات: بند
    محسوب بقواعد (ضريبة/تأمينات) أو بنسبة من الأساسي ليس له مبلغ ثابت،
    فيُستبعد من الإجمالي ويُكتب «بالقواعد» في جدول البنود.
    """
    active = [
        row
        for row in EmployeeComponent.objects.filter(
            employee=employee, is_active=True, component__is_active=True
        ).select_related("component")
    ]
    earnings = sum(
        (Decimal(str(row.value)) for row in active if row.component.kind == "earning" and row.value is not None),
        Decimal("0"),
    )
    deductions = sum(
        (Decimal(str(row.value)) for row in active if row.component.kind == "deduction" and row.value is not None),
        Decimal("0"),
    )
    basic = Decimal(str(employee.basic_salary or 0))
    return {
        "basic": fmt_money(basic),
        "earnings": fmt_money(earnings),
        "deductions": fmt_money(deductions),
        # الاسم أمين: الرقم أساسي + استحقاقات محددة **بلا** الاستقطاعات
        # المحسوبة بقواعد (ضريبة/تأمينات)، فهو ليس صافيًا.
        "defined_total": fmt_money(basic + earnings - deductions),
        "insurance_wage": fmt_money(employee.insurance_wage),
        "insured": "نعم" if employee.is_insured else "لا",
    }


def employee_lifecycle_sheet(employee) -> dict:
    """حزمة ورقة «دورة حياة الموظف»: بيانات الموظف + جدول زمني + ملخص."""
    company = employee.company
    rows = []
    # التعيين: أول سطر في الورقة دائمًا، بتاريخ التعيين الفعلي.
    rows.append(
        {
            "date": employee.hire_date,
            "kind": "تعيين",
            "item": employee.position.name_ar if employee.position_id else "—",
            "old": "—",
            "new": employee.branch.name if employee.branch_id else "—",
            "by": _user_name(employee.created_by),
            "notes": f"عقد {dict(Employee.ContractType.choices).get(employee.contract_type, employee.contract_type)}"
            + (f" · إدارة {employee.department.name_ar}" if employee.department_id else ""),
        }
    )
    for history in EmployeeSalaryHistory.objects.filter(employee=employee).select_related("changed_by"):
        rows.append(
            {
                "date": history.effective_date,
                "kind": f"أساسي — {dict(EmployeeSalaryHistory.ChangeType.choices).get(history.change_type, history.change_type)}",
                "item": "الراتب الأساسي",
                "old": fmt_money(history.previous_salary),
                "new": fmt_money(history.new_salary),
                "by": _user_name(history.changed_by),
                "notes": history.reason or "",
            }
        )
    for event in EmployeeInsuranceEvent.objects.filter(employee=employee).select_related("created_by"):
        # أول اشتراك ملهوش أجر سابق: «—» لا «0.00»، لأن الصفر يعني أجرًا
        # تأمينيًا صفرًا لا «لا اشتراك سابق».
        previous = (
            "—"
            if event.action == EmployeeInsuranceEvent.Action.ENROLL or event.previous_wage_snapshot is None
            else fmt_money(event.previous_wage_snapshot)
        )
        rows.append(
            {
                "date": event.event_date,
                "kind": INSURANCE_KIND_LABELS.get(event.action, event.action),
                "item": "الأجر التأميني",
                "old": previous,
                "new": fmt_money(event.insurance_wage_snapshot),
                "by": _user_name(event.created_by),
                "notes": event.notes or "",
            }
        )
    rows.extend(_component_timeline(employee))
    rows.extend(_employee_file_timeline(employee))
    for settlement in EndOfServiceSettlement.objects.filter(employee=employee).select_related("created_by"):
        notes = f"مكافأة {fmt_money(settlement.eos_amount)}"
        if settlement.unused_leave_amount:
            notes += f" · بدل إجازات {fmt_money(settlement.unused_leave_amount)}"
        if settlement.loan_deduction:
            notes += f" · خصم سلف {fmt_money(settlement.loan_deduction)}"
        if settlement.notes:
            notes += f" · {settlement.notes}"
        rows.append(
            {
                "date": settlement.termination_date,
                "kind": "إنهاء خدمة",
                "item": dict(EndOfServiceSettlement.Reason.choices).get(settlement.reason, settlement.reason),
                "old": "—",
                "new": fmt_money(settlement.net_amount),
                "by": _user_name(settlement.created_by),
                "notes": notes,
            }
        )
    if employee.termination_date and not any(row["kind"] == "إنهاء خدمة" for row in rows):
        rows.append(
            {
                "date": employee.termination_date,
                "kind": "إنهاء خدمة",
                "item": dict(Employee.Status.choices).get(employee.status, employee.status),
                "old": "—",
                "new": "—",
                "by": "—",
                "notes": "تاريخ انتهاء الخدمة مسجَّل بلا تسوية محسوبة",
            }
        )
    # كل خلية فاضية تطلع «—»: الورقة تُقرأ سطرًا سطرًا، والفراغ فيها يُقرأ
    # كبيانات ناقصة لا كعدم وجود تغيير.
    for row in rows:
        for key in ("kind", "item", "old", "new", "by", "notes"):
            value = row.get(key)
            if value is None or not str(value).strip():
                row[key] = "—"
    # الترتيب بالتاريخ ثم بالوقت المحفوظ؛ سطر بلا تاريخ يبقى في الآخر.
    # السطر بلا تاريخ يُرتَّب على تاريخ اليوم من ساعة النظام المالية (core.clock)
    # لا من ساعة العملية: وحدات التقارير والمال لا تقرأ ساعة النظام مباشرة.
    rows.sort(key=lambda row: (row["date"] is None, row["date"] or clock_today(), row["kind"]))
    for row in rows:
        row["date_display"] = fmt_date(row["date"]) if row["date"] else "—"

    components = []
    for row in (
        EmployeeComponent.objects.filter(employee=employee)
        .select_related("component")
        .order_by("component__kind", "component__code", "effective_from")
    ):
        components.append(
            {
                "name": row.component.name_ar,
                "kind": COMPONENT_KIND_LABELS.get(row.component.kind, row.component.kind),
                "amount": fmt_money(row.value) if row.value is not None else "بالقواعد",
                "from": fmt_date(row.effective_from),
                "to": fmt_date(row.effective_to) if row.effective_to else "—",
                "status": "نشط" if row.is_active else "موقوف",
            }
        )

    return {
        "company": {
            "name": company.name,
            "name_en": company.name_en,
            "tax_number": company.tax_number,
            "phone": company.phone,
            "address": company.address,
            "logo": logo_data_uri(company),
            "currency": company.currency.code,
            "currency_symbol": company.currency.symbol or company.currency.code,
        },
        "employee": {
            "code": employee.code,
            "name": employee.full_name_ar,
            "name_en": employee.full_name_en,
            "position": employee.position.name_ar if employee.position_id else "—",
            "department": employee.department.name_ar if employee.department_id else "—",
            "branch": employee.branch.name if employee.branch_id else "—",
            "contract": dict(Employee.ContractType.choices).get(employee.contract_type, employee.contract_type),
            "status": dict(Employee.Status.choices).get(employee.status, employee.status),
            "hire_date": fmt_date(employee.hire_date),
            "termination_date": fmt_date(employee.termination_date) if employee.termination_date else "على رأس العمل",
        },
        "rows": rows,
        "components": components,
        "summary": _summary(employee),
        "printed_at": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
    }
