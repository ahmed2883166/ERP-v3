from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cheques", "0013_item227_allocation_mode"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="post_dated_issue_entry_ids",
            field=models.JSONField(
                blank=True,
                default=list,
                verbose_name="قيود إصدار الشيك المؤجل (سجل دائم)",
            ),
        ),
    ]
