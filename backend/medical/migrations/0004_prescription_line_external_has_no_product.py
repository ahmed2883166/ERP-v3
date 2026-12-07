from django.db import migrations, models


def clear_product_on_external_lines(apps, schema_editor):
    # سطور قديمة متناقضة (منتج + خارجي) كانت تُتخطى عند الصرف والفوترة؛
    # نحتفظ بنيّة «خارجي» ونفك ارتباط المنتج حتى يمر قيد قاعدة البيانات.
    PrescriptionLine = apps.get_model("medical", "PrescriptionLine")
    PrescriptionLine.objects.filter(external=True, product__isnull=False).update(product=None)


class Migration(migrations.Migration):
    dependencies = [
        ("medical", "0003_prescriptionline_unit_sale_price"),
    ]

    operations = [
        migrations.RunPython(clear_product_on_external_lines, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="prescriptionline",
            constraint=models.CheckConstraint(
                condition=models.Q(product__isnull=True) | models.Q(external=False),
                name="prescription_line_external_has_no_product",
            ),
        ),
    ]
