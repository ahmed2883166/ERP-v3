"""سياسة الإجازات تصبح إصدارات مؤرخة (بند HR عالي ١٣).

قبل: صف واحد لكل شركة (OneToOne)، فتعديل الاستحقاق ٢١→٣٠ كان يعيد حساب
السنوات الماضية بالرقم الجديد (مرحّل ٨٠ ← ١٢٥) ويغيّر بدل نهاية الخدمة
عن ماضٍ لم تكن فيه هذه القاعدة.

بعد: صف لكل إصدار بتاريخ سريان، والحساب يقرأ الإصدار الساري في التاريخ.
الصفوف القائمة تُؤرَّخ بأول سنة مالية للشركة (أو تاريخ إنشائها)، فلا يتغيّر
أي رقم قائم بعد الترحيل.
"""

from datetime import date

import django.db.models.deletion
from django.db import migrations, models


def set_effective_from(apps, schema_editor):
    """لكل سياسة قائمة: تاريخ بداية أول سنة مالية، وإلا تاريخ إنشاء الشركة."""
    LeavePolicy = apps.get_model("hr", "LeavePolicy")
    FiscalYear = apps.get_model("core", "FiscalYear")
    for policy in LeavePolicy.objects.all():
        start = (
            FiscalYear.objects.filter(company_id=policy.company_id)
            .order_by("start_date")
            .values_list("start_date", flat=True)
            .first()
        )
        if start is None:
            company = policy.company
            created = getattr(company, "created_at", None)
            start = created.date() if created is not None else date(2020, 1, 1)
        policy.effective_from = start
        policy.save(update_fields=["effective_from"])


class Migration(migrations.Migration):
    dependencies = [("hr", "0040_eos_art80_art85")]

    operations = [
        migrations.AlterField(
            model_name="leavepolicy",
            name="company",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="leave_policy_versions",
                to="core.company",
                verbose_name="الشركة",
            ),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="effective_from",
            field=models.DateField(null=True, verbose_name="سارية من"),
        ),
        migrations.RunPython(set_effective_from, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="leavepolicy",
            name="effective_from",
            field=models.DateField(verbose_name="سارية من"),
        ),
        migrations.AlterModelOptions(
            name="leavepolicy",
            options={
                "ordering": ("-effective_from",),
                "verbose_name": "سياسة إجازات",
                "verbose_name_plural": "سياسات الإجازات",
            },
        ),
        migrations.AddConstraint(
            model_name="leavepolicy",
            constraint=models.UniqueConstraint(fields=("company", "effective_from"), name="uq_leave_policy_version"),
        ),
    ]
