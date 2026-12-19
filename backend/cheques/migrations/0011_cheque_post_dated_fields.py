import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0025_merge_20261219_0810"),
        ("cheques", "0010_cheque_bounced_date_cheque_cleared_date_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="post_dated_issue_payment_id",
            field=models.PositiveIntegerField(
                blank=True,
                null=True,
                verbose_name="دفعة إصدار الشيك المؤجل",
            ),
        ),
        migrations.AddField(
            model_name="cheque",
            name="post_dated_interim_entry",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="post_dated_cheques",
                to="accounting.journalentry",
                verbose_name="قيد الشيك المؤجل الوسيط",
            ),
        ),
    ]
