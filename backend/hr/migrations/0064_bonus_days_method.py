"""طريقة «عدد أيام × أجر اليوم» في دورة المكافآت (قرار أحمد ٢٨/١٢/٢٠٢٦).

أيام على مستوى الدورة، ولقطة (أيام · أجر يوم) على كل سطر حتى يطبع الكشف ما
ضُرب فعلًا. الافتراضي صفر فلا يتغيّر أي سطر قائم.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("hr", "0067_payrollcomponent_account_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="bonusrun",
            name="days",
            field=models.PositiveIntegerField(default=0, verbose_name="عدد الأيام (طريقة عدد أيام)"),
        ),
        migrations.AddField(
            model_name="bonusline",
            name="days",
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name="عدد الأيام وقت الدورة"),
        ),
        migrations.AddField(
            model_name="bonusline",
            name="daily_rate",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                max_digits=18,
                null=True,
                verbose_name="أجر اليوم وقت الدورة",
            ),
        ),
        migrations.AlterField(
            model_name="bonusrun",
            name="calculation",
            field=models.CharField(
                choices=[
                    ("fixed", "مبلغ ثابت لكل موظف"),
                    ("percent_basic", "نسبة من الراتب الأساسي"),
                    ("days", "عدد أيام × أجر اليوم"),
                ],
                default="fixed",
                max_length=14,
                verbose_name="طريقة الاحتساب",
            ),
        ),
    ]
