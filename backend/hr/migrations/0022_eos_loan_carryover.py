"""مديونية سلف باقية بعد مقاصة نهاية الخدمة (M-056).

سلفة أكبر من المستحقات كانت تُنتج صافيًا سالبًا فلا تُرحَّل التسوية ولا
يوجد مسار تحصيل. الحقل يوثّق الباقي صريحًا بعد المقاصة الجزئية.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("hr", "0021_employee_open_national_id_unique")]

    operations = [
        migrations.AddField(
            model_name="endofservicesettlement",
            name="loan_carryover",
            field=models.DecimalField(
                decimal_places=4,
                default=0,
                max_digits=18,
                verbose_name="مديونية سلف باقية بعد المقاصة",
            ),
        ),
    ]
