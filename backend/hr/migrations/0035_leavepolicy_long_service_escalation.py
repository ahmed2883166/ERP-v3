from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0034_backfill_draft_eos_loan_carryover"),
    ]

    operations = [
        migrations.AddField(
            model_name="leavepolicy",
            name="long_service_years",
            field=models.PositiveSmallIntegerField(
                default=10,
                help_text="بعد إتمام هذه السنوات يصبح الاستحقاق السنوي «الاستحقاق بعد سنوات الخدمة». صفر = بلا تصاعد.",
                verbose_name="سنوات الخدمة لاستحقاق الإجازة الأعلى",
            ),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="long_service_annual_days",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("30"),
                help_text="الاستحقاق السنوي (سنوية) بعد إتمام سنوات الخدمة أو بلوغ سن الخمسين.",
                max_digits=8,
                verbose_name="الاستحقاق السنوي بعد سنوات الخدمة",
            ),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="long_service_age",
            field=models.PositiveSmallIntegerField(
                default=50,
                help_text="بلوغ هذا السن يرفع الاستحقاق السنوي أيضًا. صفر = بلا تصاعد بالسن.",
                verbose_name="سن التصاعد (سنة)",
            ),
        ),
    ]
