# مفتاح ربط «عجز العهدة المحمَّل على الموظف» بدل إنشاء الحساب تلقائيًا.
#
# هجرة 0024 كانت تُنشئ حساب 1155 لكل شركة (get_or_create) لأن التقارير
# تصنّفه ضمن الأصول المتداولة. قاعدة المالك: البرنامج لا ينشئ حسابات في شجرة
# الشركة — الحساب يُربط. فالهجرة هنا:
#   1. تضيف مفتاح الربط `shortage_receivable_account`.
#   2. تملؤه بالحساب 1155 **إن كان موجودًا فعلًا** في دليل الشركة (ربط
#      تلقائي بالحساب القائم، بلا إنشاء حساب جديد).
# و0024 صارت لا-تفعل: من أنشأت له الحساب سابقًا يحتفظ به، ومن لا حساب له
# يربط حسابه من الشاشة.

import django.db.models.deletion
from django.db import migrations, models

LEGACY_CODE = "1155"


def link_existing_account(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    for settings_row in AccountingSettings.objects.filter(shortage_receivable_account__isnull=True):
        account = ChartOfAccount.objects.filter(company_id=settings_row.company_id, code=LEGACY_CODE).first()
        if account is None:
            continue
        settings_row.shortage_receivable_account_id = account.pk
        settings_row.save(update_fields=["shortage_receivable_account"])


def unlink(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    AccountingSettings.objects.update(shortage_receivable_account=None)


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0034_leave_provision_links"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="shortage_receivable_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_shortage_receivable",
                to="accounting.chartofaccount",
                verbose_name="حساب عجز العهدة المحمَّل على الموظف",
                help_text="ذمة مدينة على الموظف عن عجز عهدة — لا يُنشأ تلقائيًا؛ يُربط من شجرة الشركة.",
            ),
        ),
        migrations.RunPython(link_existing_account, unlink),
    ]
