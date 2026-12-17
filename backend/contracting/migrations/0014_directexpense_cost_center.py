"""مركز التكلفة على المصروف المباشر — بند ٨٧ (تقرير ١٦ ديسمبر).

المصروف المباشر يُقيَّد على 6300 (حساب مصروف تحليلي)، وكان بلا حقل مركز
تكلفة فخرج من التقرير التحليلي. الحقل اختياري، ويصبح مطلوبًا في الخدمة
إذا كانت الشركة تعمل بمراكز تكلفة نشطة.
"""

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("contracting", "0013_materialissue_returned_quantity_materialissuereturn"),
        ("cost_centers", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="directexpense",
            name="cost_center",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="direct_expenses",
                to="cost_centers.costcenter",
                verbose_name="مركز التكلفة",
            ),
        ),
    ]
