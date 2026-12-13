"""توحيد صيغة التاريخ في أوصاف القيود المحفوظة: ISO ← dd/mm/yyyy.

قيود العكس القديمة حُفظت بأوصاف فيها تاريخ ISO («عكس قيد JE-00062 بتاريخ
2026-12-10: …») قبل توحيد الصيغة. هذه الهجرة تحوّل ما في الأوصاف فقط:
«2026-12-10» ← «10/12/2026»، بلا أي تغيير في المبالغ أو الحسابات.

آمنة للتشغيل أكثر من مرة: النمط لا يطابق إلا تاريخًا بصيغة ISO، فالتشغيل
الثاني لا يجد ما يغيّره. وتُسجَّل في سجل التدقيق مرة واحدة بعدد الصفوف
التي تغيّرت فعلًا (ولا يُسجَّل شيء إن لم يتغيّر صف).
"""

import re

from django.db import migrations

# تاريخ ISO كامل داخل نص: لا جزء من رقم أطول.
ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")


def to_dmy(match: re.Match) -> str:
    year, month, day = match.group(1), match.group(2), match.group(3)
    return f"{day}/{month}/{year}"


def forwards(apps, schema_editor):
    JournalEntry = apps.get_model("accounting", "JournalEntry")
    changed = 0
    for entry in JournalEntry.objects.exclude(description="").iterator():
        fixed = ISO_DATE.sub(to_dmy, entry.description)
        if fixed != entry.description:
            entry.description = fixed
            entry.save(update_fields=["description"])
            changed += 1
    if changed:
        # استيراد مؤجّل: كود التدقيق الحالي لا يُحمَّل إلا عند الحاجة الفعلية.
        from audit.services import log_action

        log_action(
            action="update",
            resource_type="journal_entry",
            label="توحيد صيغة التاريخ في أوصاف القيود",
            details={
                "changed_rows": changed,
                "from_format": "yyyy-mm-dd",
                "to_format": "dd/mm/yyyy",
            },
        )


def backwards(apps, schema_editor):
    """لا رجوع: تحويل dd/mm/yyyy إلى ISO قد يمسّ تواريخ كتبها المستخدم بنفسه."""
    return


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0016_journal_entry_number_at_posting"),
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
