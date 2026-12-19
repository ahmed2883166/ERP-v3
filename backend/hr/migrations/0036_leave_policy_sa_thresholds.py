"""HR-12: عتبة الإجازة الأعلى للشركات السعودية ٥ سنوات وبلا شرط سن.

افتراضيات LeavePolicy كانت مصرية لكل بلد (١٠ سنوات أو سن ٥٠)، فسياسة شركة
سعودية قائمة لا ترفع الاستحقاق إلى ٣٠ يومًا قبل ١٠ سنوات، بينما نظام العمل
السعودي م109 يرفعه بعد خمس سنوات بلا شرط سن. تُحدَّث الصفوف التي ما زالت
على الافتراضيات المصرية حرفيًا فقط (١٠ و٥٠) — أي تعديل يدوي يُترك كما هو.
"""

from django.db import migrations


def forwards(apps, schema_editor):
    LeavePolicy = apps.get_model("hr", "LeavePolicy")
    LeavePolicy.objects.filter(
        company__country="SA",
        long_service_years=10,
        long_service_age=50,
    ).update(long_service_years=5, long_service_age=0)


class Migration(migrations.Migration):
    dependencies = [("hr", "0035_leavepolicy_long_service_escalation")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
