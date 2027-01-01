"""ربط «صندوق النثريات» (1020) كإعداد محاسبة.

الحقل جديد، فكل شركة قائمة تُربط بحسابها الحالي 1020 إن وُجد — بلا التعبئة
يفتح الصندوق على حساب افتراضي لا يعرفه دليلها المخصص.
"""

import django.db.models.deletion
from django.db import migrations, models

CODE = "1020"


def link_existing_companies(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    for row in AccountingSettings.objects.filter(petty_cash_account__isnull=True):
        account = ChartOfAccount.objects.filter(company_id=row.company_id, code=CODE).first()
        if account is not None:
            row.petty_cash_account_id = account.pk
            row.save(update_fields=["petty_cash_account"])


def unlink(apps, schema_editor):
    """رجوع: الحقل نفسه يُحذف في العملية التالية، فلا شيء يُعاد."""
    return


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0065_accountingsettings_deposits_in_transit_account"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="petty_cash_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_petty_cash",
                to="accounting.chartofaccount",
                verbose_name="حساب صندوق النثريات",
            ),
        ),
        migrations.RunPython(link_existing_companies, unlink),
    ]
