"""تثبيت حساب الالتزام على صفوف التسوية القديمة: 2200 صافي الموظفين.

كان الاتفاق «NULL يعني 2200» في التعليق وحده؛ الهجرة تجعله صريحًا في
البيانات حتى لا يختلف قارئ عن آخر.
"""

from django.db import migrations


def fill_liability_account(apps, schema_editor):
    PayrollLiabilitySettlement = apps.get_model("hr", "PayrollLiabilitySettlement")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    rows = PayrollLiabilitySettlement.objects.filter(liability_account__isnull=True)
    for settlement in rows.iterator():
        account = ChartOfAccount.objects.filter(company_id=settlement.company_id, code="2200").first()
        if account is None:
            continue
        settlement.liability_account = account
        settlement.save(update_fields=["liability_account"])


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0018_payrollliabilitysettlement_liability_account"),
        ("accounting", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(fill_liability_account, migrations.RunPython.noop),
    ]
