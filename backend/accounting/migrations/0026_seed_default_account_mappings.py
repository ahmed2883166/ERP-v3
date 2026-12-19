"""ربط الحسابات المحاسبية بحسابات الدليل الافتراضي للشركات القائمة.

قرار ١٩ ديسمبر ٢٠٢٦: الشركة تبدأ قادرة على تسليم بوليصة وترحيل مصروف
رحلة بلا خطوة إعداد يدوية، فلا يتوقف أول عمل على ربط يُنسى.

الربط يُقرأ بالكود من دليل الشركة نفسه: لا يُنشأ حساب ولا تُعدَّل الشجرة،
والربط الموجود (اختيار المحاسب) لا يُمسّ. الحساب الغائب أو غير النشط أو
ذو نوع مختلف يُترك بلا ربط، فتظهر فجوته في شاشة ربط الحسابات المحاسبية
بالرسالة التي تسمّي الحساب الناقص.
"""

from django.db import migrations

# (حقل الربط، كود الحساب في الدليل الافتراضي، نوعه المتوقع)
DEFAULT_MAPPINGS = (
    ("unbilled_revenue_account", "4010", "revenue"),
    ("unbilled_receivable_account", "1230", "asset"),
    ("transport_cost_account", "6100", "expense"),
    ("owner_payable_account", "2000", "liability"),
    ("accrued_expense_account", "2120", "liability"),
    ("trip_expense_account", "6100", "expense"),
)


def seed_default_mappings(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")

    for company in Company.objects.all():
        accounts = {account.code: account for account in ChartOfAccount.objects.filter(company=company, is_active=True)}
        settings_row, _created = AccountingSettings.objects.get_or_create(company=company)
        changed = []
        for field, code, kind in DEFAULT_MAPPINGS:
            if getattr(settings_row, f"{field}_id") is not None:
                continue
            account = accounts.get(code)
            if account is None or account.kind != kind:
                continue
            setattr(settings_row, field, account)
            changed.append(field)
        if changed:
            settings_row.save(update_fields=[*changed, "updated_at"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0025_merge_20261219_0810"),
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [
        migrations.RunPython(seed_default_mappings, migrations.RunPython.noop),
    ]
