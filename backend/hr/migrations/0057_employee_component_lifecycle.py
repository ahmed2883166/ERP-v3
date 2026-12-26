"""دورة حياة إسناد بنود المرتبات: من أسند ومتى أوقف + إسناد البنود القائمة.

قرار أحمد (٢٦ ديسمبر ٢٠٢٦): كل بنود المرتبات النشطة تنزل تلقائيًا على كل
الموظفين، والموظف اللي مش خاضع لبند يتشال من عنده هو وحده. الحذف صار
إيقافًا مؤرخًا (is_active=False + deactivated_at) لا حذفًا للصف — لأن
الحذف كان يجعل المزامنة التالية تعيد البند من غير ما يظهر إن حد أوقفه.

الهجرة تحمل جزأين:
1. عمودان جديدان: من أسند البند (created_by) ومن أوقفه ومتى.
2. تعبئة الموظفين الموجودين: إسناد كل بند نشط غير قانوني لكل موظف لا
   يملك له صفًا أصلًا. البنود القانونية (ضريبة/تأمينات) لم تُمس — مسارها
   assign_default_components حسب علامة «مؤمّن عليه».

تاريخ السريان في التعبئة هو تاريخ تشغيل الهجرة لا تاريخ التعيين: إسناد
بند بأثر رجعي كان سيغيّر احتساب دورات مرتب قديمة أُعيد حسابها.
"""

from datetime import date

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


STATUTORY_METHODS = ("employee_insurance", "employer_insurance", "progressive_tax")
# أنواع المكافآت ليست مستحقًا شهريًا: تُصرف بدورة مكافآت أو سجل مكافأة.
BONUS_CODES = ("BONUS-PERF", "BONUS-EID")


def assign_active_components(apps, schema_editor):
    Employee = apps.get_model("hr", "Employee")
    PayrollComponent = apps.get_model("hr", "PayrollComponent")
    EmployeeComponent = apps.get_model("hr", "EmployeeComponent")

    today = date.today()
    components_by_company = {}
    for component in (
        PayrollComponent.objects.filter(is_active=True)
        .exclude(method__in=STATUTORY_METHODS)
        .exclude(code__in=BONUS_CODES)
        .values("id", "company_id")
    ):
        components_by_company.setdefault(component["company_id"], []).append(component["id"])
    if not components_by_company:
        return

    batch = []
    for employee in Employee.objects.only("id", "company_id").iterator():
        component_ids = components_by_company.get(employee.company_id) or []
        if not component_ids:
            continue
        existing = set(EmployeeComponent.objects.filter(employee_id=employee.id).values_list("component_id", flat=True))
        for component_id in component_ids:
            if component_id in existing:
                continue
            batch.append(
                EmployeeComponent(
                    employee_id=employee.id,
                    component_id=component_id,
                    effective_from=today,
                    is_active=True,
                )
            )
        if len(batch) >= 500:
            EmployeeComponent.objects.bulk_create(batch)
            batch.clear()
    if batch:
        EmployeeComponent.objects.bulk_create(batch)


def noop(apps, schema_editor):
    """التراجع لا يحذف إسنادات: حذفها كان سيوقف بنودًا يعمل عليها مرتب جارٍ."""


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0056_bonusline_basic_salary_snapshot"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="employeecomponent",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="hr_component_assignments_created",
                to=settings.AUTH_USER_MODEL,
                verbose_name="أسنده",
            ),
        ),
        migrations.AddField(
            model_name="employeecomponent",
            name="deactivated_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="أُوقف في"),
        ),
        migrations.AddField(
            model_name="employeecomponent",
            name="deactivated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="hr_component_assignments_deactivated",
                to=settings.AUTH_USER_MODEL,
                verbose_name="أوقفه",
            ),
        ),
        migrations.RunPython(assign_active_components, noop),
    ]
