from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("contracting", "0029_progressbilling_wht_amount_progressbilling_wht_rate")]

    operations = [
        migrations.AddField(
            model_name="project",
            name="budget_enforcement",
            field=models.CharField(
                choices=[
                    ("INHERIT", "حسب ضبط الشركة"),
                    ("WARN", "تحذير فقط"),
                    ("BLOCK", "منع التجاوز"),
                ],
                default="INHERIT",
                max_length=8,
                verbose_name="ضبط تجاوز الميزانية",
            ),
        ),
        migrations.AddField(
            model_name="contract",
            name="retention_due_date",
            field=models.DateField(blank=True, null=True, verbose_name="تاريخ استحقاق إفراج المحجوز"),
        ),
    ]
