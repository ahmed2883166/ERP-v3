# دورة اعتماد فواتير المبيعات: حالات جديدة + سبب الرفض + المعتمِد.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0003_alter_stockmovement_kind"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="salesinvoice",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "مسودة"),
                    ("PENDING_APPROVAL", "بانتظار الاعتماد"),
                    ("APPROVED", "معتمدة"),
                    ("REJECTED", "مرفوضة"),
                    ("POSTED", "مرحّلة"),
                    ("REVERSED", "معكوسة"),
                ],
                default="DRAFT",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="rejection_reason",
            field=models.TextField(blank=True, verbose_name="سبب الرفض"),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="approved_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="approved_sales_invoices",
                to=settings.AUTH_USER_MODEL,
                verbose_name="اعتمدها",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="approved_at",
            field=models.DateTimeField(null=True, blank=True, verbose_name="وقت الاعتماد"),
        ),
    ]
