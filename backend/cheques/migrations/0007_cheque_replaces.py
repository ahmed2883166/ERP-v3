import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cheques", "0006_alter_cheque_unique_together_cheque_action_date_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="replaces",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="replaced_by",
                to="cheques.cheque",
                verbose_name="يستبدل الشيك",
            ),
        ),
    ]
