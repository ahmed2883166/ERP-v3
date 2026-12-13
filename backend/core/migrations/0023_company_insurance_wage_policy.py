import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0022_company_logo"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="insurance_wage_policy",
            field=models.CharField(
                choices=[("warn", "تنبيه فقط"), ("auto", "تحديث تلقائي")],
                default="warn",
                max_length=8,
                verbose_name="سلوك مراجعة أجر التأمين",
            ),
        ),
        migrations.AddField(
            model_name="company",
            name="insurance_review_month",
            field=models.PositiveSmallIntegerField(
                blank=True,
                null=True,
                default=7,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(12),
                ],
                verbose_name="شهر مراجعة أجر التأمين (1-12)",
            ),
        ),
    ]
