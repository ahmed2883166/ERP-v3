# ترحيل بيانات: حسابات الخزينة القديمة بلا فرع تُنسب إلى الفرع
# الرئيسي لشركتها (كل شركة لها فرع رئيسي واحد منذ الإعداد).
from django.db import migrations


def backfill_branch(apps, schema_editor):
    TreasuryAccount = apps.get_model("treasury", "TreasuryAccount")
    Branch = apps.get_model("core", "Branch")
    for account in TreasuryAccount.objects.filter(branch__isnull=True).select_related("company"):
        main = Branch.objects.filter(company=account.company, is_main=True).first()
        if main is None:
            main = Branch.objects.filter(company=account.company).first()
        if main is not None:
            account.branch = main
            account.save(update_fields=["branch"])


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0003_account_branch"),
    ]

    operations = [migrations.RunPython(backfill_branch, migrations.RunPython.noop)]
