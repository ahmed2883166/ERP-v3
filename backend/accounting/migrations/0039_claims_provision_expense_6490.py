"""نقل حساب «مصروف مخصص مطالبات مشكوك في تحصيلها» من 6405 إلى 6490.

بند ٥١ كان أضاف الحساب بكود 6405، وهو داخل تسلسل الإهلاك (6400 إهلاك
الأصول، 6401 خسائر الاستبعاد): أي شركة تنشئ حساب إهلاك فرعيًا بكود 6405
تحت 6400 تصطدم بقيد التفرد (company, code)، والتصنيف نفسه غلط — مخصص
مطالبات تأمين ليس إهلاكًا.

الهجرة **تغيّر كود الصف القائم** (لا تُنشئ حسابًا جديدًا)، فحساب الشركة
الذي رُحّلت عليه قيود المخصص يبقى هو نفسه برصيده وقيوده — يتغيّر كوده
وحده. وإن كانت الشركة قد أنشأت 6490 يدويًا من قبل، يبقى 6405 كما هو حتى
لا يُدمج حسابان مختلفان برصيدين في صف واحد.
"""

from django.db import migrations

OLD_CODE = "6405"
NEW_CODE = "6490"


def move_account(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    rows = ChartOfAccount.objects.filter(code=OLD_CODE)
    for account in rows.iterator():
        # 6490 موجود عند نفس الشركة: لا دمج — الصف القديم يبقى كما هو.
        if ChartOfAccount.objects.filter(company_id=account.company_id, code=NEW_CODE).exists():
            continue
        account.code = NEW_CODE
        account.save(update_fields=["code"])


def move_back(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    rows = ChartOfAccount.objects.filter(code=NEW_CODE)
    for account in rows.iterator():
        if ChartOfAccount.objects.filter(company_id=account.company_id, code=OLD_CODE).exists():
            continue
        account.code = OLD_CODE
        account.save(update_fields=["code"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0038_accountingsettings_medical_claims_provision_account"),
    ]

    operations = [
        migrations.RunPython(move_account, move_back),
    ]
