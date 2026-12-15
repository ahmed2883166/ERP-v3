# تعبئة الدور الرقابي لحسابات الدليل القائمة.

from django.db import migrations, models


def fill_control_roles(apps, schema_editor):
    """يضبط الدور الرقابي للحسابات التي كودها في القائمة الافتراضية ونوعها مطابق.

    لا يُغيَّر أي حساب لا يطابق (كود مستخدم لطبيعة أخرى في دليل مخصص): الدور
    قرار مالك الدليل، والتعبئة هنا للدليل الافتراضي وحده.
    """
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    from accounting.services import _DEFAULT_CHART_KINDS, CONTROL_ACCOUNT_CODES

    for code in CONTROL_ACCOUNT_CODES:
        expected = _DEFAULT_CHART_KINDS.get(code)
        qs = ChartOfAccount.objects.filter(code=code, control_role="")
        if expected is not None:
            qs = qs.filter(kind=expected)
        qs.update(control_role=code)


class Migration(migrations.Migration):
    dependencies = [("accounting", "0020_journalentry_uniq_posted_fx_revaluation_per_date")]

    operations = [
        migrations.AddField(
            model_name="chartofaccount",
            name="control_role",
            field=models.CharField(blank=True, default="", max_length=64, verbose_name="الدور الرقابي"),
        ),
        migrations.RunPython(fill_control_roles, migrations.RunPython.noop),
    ]
