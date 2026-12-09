from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0015_company_prevent_self_approval"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="theme",
            field=models.CharField(
                choices=[
                    ("light", "فاتح"),
                    ("dark", "داكن"),
                    ("emerald", "زمردي"),
                    ("emerald-dark", "زمردي داكن"),
                    ("ocean", "محيطي"),
                ],
                default="light",
                max_length=20,
                verbose_name="الثيم",
            ),
        ),
    ]
