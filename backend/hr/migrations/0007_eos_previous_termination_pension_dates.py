from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0006_employee_device_code_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="endofservicesettlement",
            name="previous_termination_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="endofservicesettlement",
            name="previous_pension_date",
            field=models.DateField(blank=True, null=True),
        ),
    ]
