"""عزل العلاوة غير المضمومة عن وعاء نهاية الخدمة (قرار أحمد ٢٨/١٢/٢٠٢٦).

قاعدة `component_in_eos_base` كانت تدخل أي بند ثابت أو نسبي في الوعاء
افتراضيًا، فالعلاوة التي تُصرف كبند مستقل (غير مضمومة على الأساسي) كانت
تزوّد مخصص نهاية الخدمة شهريًا بلا سند. العلامة الجديدة تسبق القاعدة،
وافتراضيها «لا» فلا يتغيّر أي بند قائم.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("hr", "0061_seed_egypt_tax_versions_again"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrollcomponent",
            name="excludes_from_eos_base",
            field=models.BooleanField(default=False, verbose_name="مستثنى من وعاء نهاية الخدمة"),
        ),
    ]
