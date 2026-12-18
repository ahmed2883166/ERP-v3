"""قيد فريد جزئي على الرقم القومي للسجلات المفتوحة (M-059).

الفحص في `Employee.clean()` يمنع سجلين مفتوحين بنفس الرقم في مسار واحد،
لكن طلبين متزامنين يمرّان معًا. القيد يحسمها على مستوى قاعدة البيانات.
قبل إضافته تُفحص البيانات القائمة: سجلان مفتوحان بنفس البصمة يوقفان
الترقية برسالة تسمّي السجلات بدل فشل غامض.
"""

from django.db import migrations, models


def check_open_national_ids(apps, schema_editor):
    Employee = apps.get_model("hr", "Employee")
    seen = {}
    clashes = []
    for employee in Employee.objects.exclude(employment_status__in=("resigned", "retired")).exclude(
        national_id_bidx=""
    ):
        key = (employee.company_id, employee.national_id_bidx)
        if key in seen:
            clashes.append((seen[key], employee))
        else:
            seen[key] = employee
    if clashes:
        lines = [
            f"  شركة {first.company_id}: الموظف {first.code} (id={first.pk}) والموظف {second.code} (id={second.pk})"
            for first, second in clashes[:20]
        ]
        raise RuntimeError(
            "لا يمكن إضافة القيد الفريد على الرقم القومي: توجد سجلات مفتوحة مكررة.\n"
            "أغلق أحد السجلين أو صحّح الرقم القومي ثم أعد الترقية:\n" + "\n".join(lines)
        )


class Migration(migrations.Migration):
    dependencies = [("hr", "0020_employee_previous_employee")]

    operations = [
        migrations.RunPython(check_open_national_ids, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="employee",
            constraint=models.UniqueConstraint(
                fields=("company", "national_id_bidx"),
                condition=~models.Q(employment_status__in=("resigned", "retired"))
                & ~models.Q(national_id_bidx=""),
                name="uq_hr_employee_open_national_id",
            ),
        ),
    ]
