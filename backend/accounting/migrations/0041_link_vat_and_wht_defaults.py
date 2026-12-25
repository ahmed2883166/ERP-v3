"""ربط ضريبة المدخلات (2100) والخصم من المنبع (2130) للشركات القائمة.

الربط الافتراضي عند بذر الدليل يخص الشركات الجديدة؛ الشركات القائمة كانت
تعمل فقط بعد ربط يدوي، وأول شهادة باطن بضريبة أو أول تسوية خصم منبع فيها
كانت تُرفض برسالة «الحساب غير مربوط». الهجرة تكمل الربط حيث الحقل فارغ
والحساب موجود في دليل الشركة — ولا تمسّ ربطًا اختاره المستخدم.
"""

from django.db import migrations


def link_defaults(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    for settings_row in AccountingSettings.objects.all().iterator():
        updated = []
        for field, code in (("input_vat_account", "2100"), ("withholding_tax_account", "2130")):
            if getattr(settings_row, f"{field}_id") is not None:
                continue
            account = ChartOfAccount.objects.filter(company_id=settings_row.company_id, code=code).first()
            if account is not None:
                setattr(settings_row, field, account)
                updated.append(field)
        if updated:
            settings_row.save(update_fields=updated)


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0040_journalline_partner"),
    ]

    operations = [
        # الرجوع لا يمسح ربطًا: لا طريقة لمعرفة أي صف كتبته الهجرة وأي صف
        # كان مربوطًا قبلها، فمسح الكل كان يُفقد ربطًا اختاره المستخدم
        # (شركة كان 2130 مربوطًا فيها قبل الهجرة ترجع None بعد العكس).
        migrations.RunPython(link_defaults, migrations.RunPython.noop),
    ]
