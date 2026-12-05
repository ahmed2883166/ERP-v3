from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0008_company_count_counter_company_delivery_counter_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="theme",
            field=models.CharField(
                choices=[
                    ("light", "فاتح"),
                    ("dark", "داكن"),
                    ("emerald", "زمردي"),
                    ("ocean", "محيطي"),
                ],
                default="light",
                max_length=20,
                verbose_name="الثيم",
            ),
        ),
    ]
