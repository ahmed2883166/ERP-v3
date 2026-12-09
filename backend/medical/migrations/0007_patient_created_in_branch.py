"""فرع فتح ملف المريض — تسجيل لا تقييد.

ملف المريض واحد للشركة كلها (التاريخ الطبي لا يتفرق بين الفروع)،
فـcreated_in_branch يسجّل الفرع الذي فتح الملف ولا يحصر ظهوره فيه.
ظهور الملف لفرع يعني علاقة خدمة قائمة: أُنشئ الملف في الفرع، أو له
زيارة فيه، أو موعد مع طبيب منه. الصفوف بلا فرع فتح (قديمة) تبقى
ظاهرة كما كانت قبل الميزة.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("medical", "0006_visitinvoiceline_uniq_visit_invoice_line_lab_order"),
    ]

    operations = [
        migrations.AddField(
            model_name="patient",
            name="created_in_branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="patients_created",
                to="core.branch",
                verbose_name="الفرع الذي فُتح فيه الملف",
            ),
        ),
    ]
