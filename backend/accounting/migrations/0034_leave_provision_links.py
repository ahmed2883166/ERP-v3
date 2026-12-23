# مخصص الإجازات: مفتاحا ربط في إعدادات المحاسبة + نقل السطور القديمة.
#
# قاعدة المالك (٩ ديسمبر): البرنامج **لا ينشئ حسابات في شجرة الشركة**. الحساب
# يأتي من ربط صريح في إعدادات المحاسبة، وغياب الربط يوقف العملية برسالة تسمّي
# الحساب الناقص. فالهجرة هنا:
#   1. تضيف مفتاحَي الربط: حساب التزام المخصص وحساب مصروفه التقديري.
#   2. تنقل سطور المخصص القديمة (2120 + الوسم [LEAVE-EMP-<id>]) إلى حساب
#      الالتزام **إن كان مربوطًا**. غير المربوط لا يُنشأ له حساب ولا تُنقل
#      سطوره: تبقى على 2120 حتى يربط المشغّل حسابه، ثم يعيد الترحيل.
# سطر المصروف القديم على 6200 لا يُعاد تصنيفه بأثر رجعي: قيد منشور يُقرأ كما
# رُحّل، وتغيير حسابه يغيّر قائمة دخل سنة أُقفلت.

import django.db.models.deletion
from django.db import migrations, models

TAG = "[LEAVE-EMP-"
LEGACY_LIABILITY_CODE = "2120"


def move_legacy_lines(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    JournalLine = apps.get_model("accounting", "JournalLine")
    for settings_row in AccountingSettings.objects.exclude(leave_provision_account__isnull=True).select_related(
        "leave_provision_account"
    ):
        account = settings_row.leave_provision_account
        if account is None:
            continue
        JournalLine.objects.filter(
            entry__company_id=settings_row.company_id,
            account__code=LEGACY_LIABILITY_CODE,
            description__contains=TAG,
        ).update(account_id=account.pk)


def move_legacy_lines_back(apps, schema_editor):
    AccountingSettings = apps.get_model("accounting", "AccountingSettings")
    JournalLine = apps.get_model("accounting", "JournalLine")
    for settings_row in AccountingSettings.objects.exclude(leave_provision_account__isnull=True):
        legacy = (
            JournalLine.objects.filter(entry__company_id=settings_row.company_id, account__code=LEGACY_LIABILITY_CODE)
            .values("account_id")
            .first()
        )
        if legacy is None:
            continue
        JournalLine.objects.filter(
            entry__company_id=settings_row.company_id,
            account_id=settings_row.leave_provision_account_id,
            description__contains=TAG,
        ).update(account_id=legacy["account_id"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0033_interest_expense_accounts"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="leave_provision_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_leave_provision",
                to="accounting.chartofaccount",
                verbose_name="حساب مخصص الإجازات (الالتزام)",
                help_text="حساب الالتزام الذي يُقيَّد عليه مخصص الإجازات — عادةً حساب فرعي تحت «مصروفات مستحقة».",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="leave_provision_expense_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_leave_provision_expense",
                to="accounting.chartofaccount",
                verbose_name="حساب مصروف مخصص الإجازات",
                help_text="حساب المصروف التقديري للمخصص — منفصل عن حساب مصروف المرتبات النقدي.",
            ),
        ),
        migrations.RunPython(move_legacy_lines, move_legacy_lines_back),
    ]
