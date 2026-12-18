"""ZATCA: عنوان المنشأة، العدّاد التسلسلي (ICV)، وبصمة الفاتورة.

- حقول عنوان المورّد على إعدادات الربط: رقم المبنى أربعة أرقام (BR-KSA-37)
  والمدينة والحي والرمز البريدي — العنوان النصي الحر لا يكفي للمستند.
- ICV (KSA-16) لكل سجل فاتورة، وبصمة الفاتورة التي تصير PIH للتالية.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0007_integrationsettings_eta_access_token_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="integrationsettings",
            name="seller_building_number",
            field=models.CharField(blank=True, max_length=4, verbose_name="رقم المبنى (٤ أرقام)"),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="seller_street",
            field=models.CharField(blank=True, max_length=255, verbose_name="الشارع"),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="seller_district",
            field=models.CharField(blank=True, max_length=255, verbose_name="الحي"),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="seller_city",
            field=models.CharField(blank=True, max_length=255, verbose_name="المدينة"),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="seller_postal_code",
            field=models.CharField(blank=True, max_length=16, verbose_name="الرمز البريدي"),
        ),
        migrations.AddField(
            model_name="einvoicerecord",
            name="icv",
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name="العدّاد التسلسلي (ICV)"),
        ),
        migrations.AddField(
            model_name="einvoicerecord",
            name="invoice_hash",
            field=models.CharField(blank=True, max_length=128, verbose_name="بصمة الفاتورة (ZATCA)"),
        ),
        migrations.AddConstraint(
            model_name="einvoicerecord",
            constraint=models.UniqueConstraint(
                condition=models.Q(("icv__isnull", False)),
                fields=("company", "icv"),
                name="uq_einvoice_icv_per_company",
            ),
        ),
    ]
