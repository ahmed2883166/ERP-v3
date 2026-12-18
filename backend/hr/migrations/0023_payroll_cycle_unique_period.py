"""دورة مرتبات واحدة لكل شركة في الفترة (M-048).

دورتان لنفس الفترة كانتا ممكنتين: كل دورة لا ترى الأخرى في حساب المخصوم
السابق، فتتكرر تسوية الضريبة السنوية.

قبل القيد: الدورة الفاضية (مسودة/محسوبة بلا نتائج) تُحذف لأنها بلا أثر،
والدورات المكررة المرحّلة أو المصروفة توقف الترقية برسالة تسمّيها — لا
تُمسح مستندات مالية تلقائيًا.
"""

from django.db import migrations, models


def clean_duplicate_cycles(apps, schema_editor):
    PayrollCycle = apps.get_model("hr", "PayrollCycle")
    PayrollResult = apps.get_model("hr", "PayrollResult")
    seen = {}
    for cycle in PayrollCycle.objects.order_by("company_id", "period_start", "period_end", "id"):
        seen.setdefault((cycle.company_id, cycle.period_start, cycle.period_end), []).append(cycle)
    for key, cycles in seen.items():
        if len(cycles) < 2:
            continue
        for extra in cycles[1:]:
            has_results = PayrollResult.objects.filter(cycle=extra).exists()
            if not has_results and extra.status in ("draft", "calculated"):
                extra.delete()
                continue
            raise RuntimeError(
                "لا يمكن إضافة قيد «دورة واحدة لكل فترة»: توجد دورات مكررة لنفس الفترة.\n"
                f"  شركة {key[0]} — {key[1]} إلى {key[2]}: الدورات {[c.pk for c in cycles]} "
                f"(المحتفظ بها {cycles[0].pk}).\n"
                "اعكس أو احذف الدورات الزائدة ثم أعد الترقية."
            )


class Migration(migrations.Migration):
    dependencies = [("hr", "0022_eos_loan_carryover")]

    operations = [
        migrations.RunPython(clean_duplicate_cycles, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="payrollcycle",
            constraint=models.UniqueConstraint(
                fields=("company", "period_start", "period_end"),
                name="uq_hr_cycle_period",
            ),
        ),
    ]
