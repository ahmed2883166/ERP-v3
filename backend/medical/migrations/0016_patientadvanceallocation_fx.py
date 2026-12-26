# تخصيص سلفة مريض على فاتورة بعملة أجنبية: المبلغ الأجنبي المسدد وقيمته الدفترية.
#
# السلفة تُقبض بالعملة الأساسية وذمة الفاتورة مسجَّلة بعملتها بسعر يوم الفاتورة.
# بلا هذين الحقلين كان التخصيص على فاتورة أجنبية مرفوضًا صراحةً (بند ٤٧)، فيبقى
# المريض مدينًا بالفاتورة وسلفته مفتوحة في 2145 في الوقت نفسه. الحقول nullable
# فلا يتغير أي تخصيص قائم.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("medical", "0015_medicalpackage_patientadvance_and_more")]

    operations = [
        migrations.AddField(
            model_name="patientadvanceallocation",
            name="settled_fc",
            field=models.DecimalField("المبلغ الأجنبي المسدد", max_digits=15, decimal_places=2, null=True, blank=True),
        ),
        migrations.AddField(
            model_name="patientadvanceallocation",
            name="settled_base",
            field=models.DecimalField(
                "المسدد بالأساسي (المستحق الأصلي)", max_digits=15, decimal_places=2, null=True, blank=True
            ),
        ),
        migrations.AddField(
            model_name="patientadvanceallocation",
            name="carrying_settled",
            field=models.DecimalField(
                "القيمة الدفترية للجزء المسدد", max_digits=15, decimal_places=2, null=True, blank=True
            ),
        ),
    ]
