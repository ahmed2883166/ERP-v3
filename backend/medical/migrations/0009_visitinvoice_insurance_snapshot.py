from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("medical", "0008_md_document_numbers_at_posting"),
    ]

    operations = [
        migrations.AddField(
            model_name="visitinvoice",
            name="insurance_company",
            field=models.CharField(blank=True, max_length=128, verbose_name="شركة التأمين وقت الفاتورة"),
        ),
        migrations.AddField(
            model_name="visitinvoice",
            name="insurance_policy_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="رقم وثيقة التأمين وقت الفاتورة"),
        ),
    ]
