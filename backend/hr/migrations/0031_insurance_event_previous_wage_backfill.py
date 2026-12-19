"""باكفيل لقطة الأجر السابق لأحداث التأمين القائمة.

كل حدث اتعمل قبل 0029 لقطته السابقة NULL، والتقسيم اليومي بيسقط على أجر
الموظف الحالي للجزأين — يعني M-051 فاضل زي ما هو على كل صف تاريخي.
اللقطة السابقة قابلة للاستنتاج بيقين من سلسلة الأحداث: أجر الحدث اللي
قبله بنفس الموظف مرتبًا بـ(event_date, id). أول حدث بس يفضل NULL لأنه
مفيش قبله.
"""

from django.db import migrations


def backfill_previous_wages(apps, schema_editor):
    Event = apps.get_model("hr", "EmployeeInsuranceEvent")
    rows = (
        Event.objects.order_by("employee_id", "event_date", "id")
        .values_list("id", "employee_id", "insurance_wage_snapshot", "previous_wage_snapshot")
        .iterator(chunk_size=2000)
    )
    last_wage = {}
    updates = []
    for pk, employee_id, wage, existing in rows:
        # السلسلة تُقرأ كاملة (فالسابق معروف للجميع)، والكتابة على **الفاضي**
        # فقط: صف اتكتبت لقطته بعد 0029 صح أصلًا، واستبدالها بلقطة الحدث
        # السابق بيسعّر الشهر بأجر قديم لو الأجر اتغير بين حدثين بلا حدث تأميني.
        if employee_id in last_wage and existing is None:
            updates.append((pk, last_wage[employee_id]))
        last_wage[employee_id] = wage
    for pk, previous in updates:
        # update لا save: لا نريد أن يعيد save() ملء اللقطة من ملف الموظف.
        Event.objects.filter(pk=pk).update(previous_wage_snapshot=previous)


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0030_bonus_run_target_period"),
    ]

    operations = [
        migrations.RunPython(backfill_previous_wages, migrations.RunPython.noop),
    ]
