from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0009_user_theme"),
    ]

    operations = [
        migrations.CreateModel(
            name="PasswordResetToken",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("token_hash", models.CharField(max_length=64, unique=True, verbose_name="بصمة الرمز")),
                ("expires_at", models.DateTimeField(verbose_name="ينتهي في")),
                ("used_at", models.DateTimeField(blank=True, null=True, verbose_name="استُخدم في")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="password_reset_tokens",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="المستخدم",
                    ),
                ),
            ],
            options={
                "verbose_name": "رمز إعادة تعيين كلمة المرور",
                "verbose_name_plural": "رموز إعادة تعيين كلمة المرور",
                "ordering": ["-created_at"],
            },
        ),
    ]
