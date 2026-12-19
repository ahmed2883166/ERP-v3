from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="block_over_budget_expense",
            field=models.BooleanField(default=False, verbose_name="منع الصرف فوق ميزانية المشروع"),
        ),
    ]
