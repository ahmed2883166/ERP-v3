from django.db import migrations, models


def mark_initialized(apps, schema_editor):
    Stock = apps.get_model("retail", "Stock")
    # متوسط موجب محفوظ مهيأ يقينًا؛ الصفر القديم يبقى غير مهيأ
    # فيُقيَّم بسعر الشراء كما كان (لا يمكن تمييز تخفيض NRV قديم
    # لصفر من رصيد لم يُهيأ متوسطه قبل هذا العلم).
    Stock.objects.filter(average_cost__gt=0).update(average_cost_initialized=True)


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0022_deliverynoteline_total_cost"),
    ]

    operations = [
        migrations.AddField(
            model_name="stock",
            name="average_cost_initialized",
            field=models.BooleanField(default=False, verbose_name="متوسط التكلفة مهيأ"),
        ),
        migrations.RunPython(mark_initialized, migrations.RunPython.noop),
    ]
