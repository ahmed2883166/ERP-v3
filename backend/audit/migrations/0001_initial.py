# Generated for ERP-v3 audit log (hand-written, verified with makemigrations --check).
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0006_company_insurance_claim_counter_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AuditLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("create", "إنشاء"),
                            ("update", "تعديل"),
                            ("delete", "حذف"),
                            ("post", "ترحيل"),
                            ("reverse", "عكس"),
                            ("approve", "اعتماد"),
                            ("reject", "رفض"),
                            ("submit", "إرسال للاعتماد"),
                        ],
                        db_index=True,
                        max_length=8,
                        verbose_name="الإجراء",
                    ),
                ),
                ("resource_type", models.CharField(db_index=True, max_length=40, verbose_name="نوع المستند")),
                (
                    "object_id",
                    models.PositiveIntegerField(blank=True, db_index=True, null=True, verbose_name="معرّف المستند"),
                ),
                ("label", models.CharField(blank=True, max_length=120, verbose_name="بيان المستند")),
                ("details", models.JSONField(blank=True, default=dict, verbose_name="التفاصيل")),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="وقت الحدث")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="audit_logs",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="audit_logs",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="المستخدم",
                    ),
                ),
            ],
            options={
                "verbose_name": "سجل تدقيق",
                "verbose_name_plural": "سجل التدقيق",
                "ordering": ("-created_at", "-pk"),
                "indexes": [
                    models.Index(fields=("company", "created_at"), name="audit_company_created_idx"),
                    models.Index(fields=("user", "created_at"), name="audit_user_created_idx"),
                    models.Index(fields=("resource_type", "created_at"), name="audit_resource_created_idx"),
                ],
            },
        ),
    ]
