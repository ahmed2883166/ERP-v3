"""علم «بند متغيّر» على عناصر المرتبات (قرار أحمد ٢٨/١٢/٢٠٢٦).

مرجع تقرير الأجر التأميني: الثابت يدخل «بدلات ثابتة»، والمتغيّر يدخل
«بنود متغيرة». الافتراضي «لا» فلا يتغيّر تصنيف أي بند قائم.
"""

# 0069 — علم «بند متغيّر» على عناصر المرتبات (مرجع تقرير الأجر التأميني).

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0068_public_holidays"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrollcomponent",
            name="is_variable",
            field=models.BooleanField(
                default=False,
                help_text="المتغيّر يدخل «بنود متغيرة» في تقرير الأجر التأميني؛ الثابت يدخل «بدلات ثابتة».",
                verbose_name="بند متغيّر",
            ),
        ),
    ]
