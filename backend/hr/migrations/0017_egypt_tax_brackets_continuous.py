"""ضريبة الدخل المصرية: شرائح متصلة تصاعدية بدل مجموعات تحذف الشرائح الصغيرة.

المجموعات القديمة (منقولة من جدول اختبارات البرنامج القديم) كانت تحذف شريحة
0% لما الوعاء السنوي يعدّى 600,000، فتنط الضريبة 4,000 جنيه مرة واحدة، ونفس
النطة عند 700/800/900 ألف و1.2 مليون. قانون 7/2024 بيدي شريحة 0% حتى 40,000
لكل الدخل. الهجرة تصحّح الإصدار المزروع بالفعل في قواعد البيانات القائمة
(البذر get_or_create لا يمسّ صفًا موجودًا).
"""

from django.db import migrations

CONTINUOUS_GROUP = {
    "income_max": None,
    "brackets": [
        {"up_to": "40000", "rate": "0"},
        {"up_to": "55000", "rate": "10"},
        {"up_to": "70000", "rate": "15"},
        {"up_to": "200000", "rate": "20"},
        {"up_to": "400000", "rate": "22.5"},
        {"up_to": "1200000", "rate": "25"},
        {"up_to": None, "rate": "27.5"},
    ],
}


def forwards(apps, schema_editor):
    TaxTableVersion = apps.get_model("hr", "TaxTableVersion")
    for version in TaxTableVersion.objects.filter(tax_table__country="EG"):
        groups = version.bracket_groups or []
        # الصف الصحيح: مجموعة واحدة بلا سقف دخل وبلا شرائح متقطعة.
        if len(groups) == 1 and groups[0].get("income_max") in (None, ""):
            continue
        version.bracket_groups = [CONTINUOUS_GROUP]
        version.save(update_fields=("bracket_groups",))


def backwards(apps, schema_editor):
    """لا رجوع: المجموعات المتقطعة كانت خطأ حسابيًا."""


class Migration(migrations.Migration):
    dependencies = [("hr", "0014_hr_cost_center")]
    operations = [migrations.RunPython(forwards, backwards)]
