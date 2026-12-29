"""حدود الزيادة: حد أدنى وأقصى اختياريان (قرار أحمد ٢٨/١٢/٢٠٢٦).

كل حد بقيمته ونوعه (مبلغ أو نسبة من أساسي كل موظف). فاضيين = بلا أي قيد،
فلا يتغيّر سلوك أي قرار قائم.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0064_bonus_days_method"),
    ]

    operations = [
        migrations.AddField(
            model_name="salaryincreasedecision",
            name="min_value",
            field=models.DecimalField(
                blank=True, decimal_places=4, max_digits=18, null=True, verbose_name="الحد الأدنى"
            ),
        ),
        migrations.AddField(
            model_name="salaryincreasedecision",
            name="min_type",
            field=models.CharField(
                choices=[("fixed", "مبلغ"), ("percent", "نسبة من الأساسي")],
                default="fixed",
                max_length=10,
                verbose_name="نوع الحد الأدنى",
            ),
        ),
        migrations.AddField(
            model_name="salaryincreasedecision",
            name="max_value",
            field=models.DecimalField(
                blank=True, decimal_places=4, max_digits=18, null=True, verbose_name="الحد الأقصى"
            ),
        ),
        migrations.AddField(
            model_name="salaryincreasedecision",
            name="max_type",
            field=models.CharField(
                choices=[("fixed", "مبلغ"), ("percent", "نسبة من الأساسي")],
                default="fixed",
                max_length=10,
                verbose_name="نوع الحد الأقصى",
            ),
        ),
    ]
