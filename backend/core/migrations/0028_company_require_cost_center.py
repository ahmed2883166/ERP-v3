from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0027_company_owner"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="require_cost_center_on_expense",
            field=models.BooleanField(
                default=False,
                verbose_name="إلزام مركز التكلفة على مستندات المصروف",
            ),
        ),
    ]
