# عكس دفعة مورّد مترابط: حالة + قيد عكس مربوط، الأصل محفوظ.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0007_journal_entry_branch"),
        ("purchasing", "0012_purchaseinvoiceline_nonrec_tax_applied"),
    ]

    operations = [
        migrations.AddField(
            model_name="supplierpayment",
            name="status",
            field=models.CharField(
                choices=[("POSTED", "مرحّلة"), ("REVERSED", "معكوسة")],
                default="POSTED",
                max_length=12,
                verbose_name="الحالة",
            ),
        ),
        migrations.AddField(
            model_name="supplierpayment",
            name="reversal_entry",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reversed_supplier_payments",
                to="accounting.journalentry",
                verbose_name="قيد العكس",
            ),
        ),
    ]
