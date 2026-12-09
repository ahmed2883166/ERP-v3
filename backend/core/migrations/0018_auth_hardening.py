from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0017_email_change_verification_and_reset_session"),
    ]

    operations = [
        migrations.CreateModel(
            name="LoginThrottle",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "scope",
                    models.CharField(
                        choices=[("account", "حساب"), ("ip", "عنوان IP")], max_length=16, verbose_name="النطاق"
                    ),
                ),
                ("key", models.CharField(max_length=64, verbose_name="المفتاح (SHA-256)")),
                ("failures", models.PositiveIntegerField(default=0, verbose_name="محاولات فاشلة في النافذة")),
                ("lock_level", models.PositiveIntegerField(default=0, verbose_name="مستوى الحظر")),
                ("last_failure_at", models.DateTimeField(blank=True, null=True, verbose_name="آخر محاولة فاشلة")),
                ("locked_until", models.DateTimeField(blank=True, null=True, verbose_name="محظور حتى")),
            ],
            options={
                "verbose_name": "عدّاد محاولات الدخول",
                "verbose_name_plural": "عدّادات محاولات الدخول",
            },
        ),
        migrations.CreateModel(
            name="RateLimitCounter",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=64, unique=True, verbose_name="المفتاح (SHA-256)")),
                ("count", models.PositiveIntegerField(default=0, verbose_name="العدد")),
                ("window_started_at", models.DateTimeField(verbose_name="بداية النافذة")),
            ],
            options={
                "verbose_name": "عدّاد حد معدل",
                "verbose_name_plural": "عدّادات حد المعدل",
            },
        ),
        migrations.AddField(
            model_name="user",
            name="must_change_password",
            field=models.BooleanField(default=False, verbose_name="يجب تغيير كلمة المرور"),
        ),
        migrations.AddConstraint(
            model_name="loginthrottle",
            constraint=models.UniqueConstraint(fields=("scope", "key"), name="uniq_login_throttle_scope_key"),
        ),
    ]
