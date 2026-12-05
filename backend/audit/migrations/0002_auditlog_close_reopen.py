# Generated for ERP-v3 year-end closing: audit actions close/reopen (hand-written, verified with makemigrations --check).
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="auditlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("create", "إنشاء"),
                    ("update", "تعديل"),
                    ("delete", "حذف"),
                    ("post", "ترحيل"),
                    ("reverse", "عكس"),
                    ("approve", "اعتماد"),
                    ("reject", "رفض"),
                    ("submit", "إرسال للاعتماد"),
                    ("close", "إقفال سنة مالية"),
                    ("reopen", "إعادة فتح سنة مالية"),
                ],
                db_index=True,
                max_length=8,
                verbose_name="الإجراء",
            ),
        ),
    ]
