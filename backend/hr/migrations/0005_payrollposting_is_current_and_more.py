from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0004_gaps_hr_recruitment_eos_bonus_trips_family"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrollposting",
            name="is_current",
            field=models.BooleanField(default=True, verbose_name="الترحيل الحالي"),
        ),
        migrations.AddConstraint(
            model_name="payrollposting",
            constraint=models.UniqueConstraint(
                condition=models.Q(is_current=True),
                fields=("cycle", "branch"),
                name="uq_hr_payroll_posting_current_cycle_branch",
            ),
        ),
    ]
