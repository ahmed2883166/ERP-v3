# شيكات برسم التحصيل — قيد الإيداع على الشيك.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0044_cheques_under_collection_account"),
        ("cheques", "0019_cheque_related_shipment_id_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="under_collection_entry",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="under_collection_cheques",
                to="accounting.journalentry",
                verbose_name="قيد شيكات برسم التحصيل",
            ),
        ),
    ]
