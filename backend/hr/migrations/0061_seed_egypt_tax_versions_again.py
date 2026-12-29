"""إكمال بذر إصدارَي جدول ضريبة الدخل المصري على القواعد التي شغّلت 0060 v1.

السبب: 0060 نُشر أولًا ببذر إصدار 175/2023 وحده، ثم عُدّل لييبذر إصدار
7/2024 أيضًا. القاعدة التي سجّلت 0060 «منفَّذة» في نسختها الأولى لا تعيد
تنفيذ الملف بعد تعديله، فتبقى بإصدار واحد (2023-10-31 → 2024-02-29) بلا
إصدار سارٍ من 2024-03-01 — واحتساب مرتبات 2024 فصاعدًا يفشل.

هذه الهجرة تُنفَّذ مرة واحدة على كل قاعدة لم تعرف التعديل، وتبذر الإصدارين
بـget_or_create (نفس منطق 0060) فلا تتكرر صفوف على القواعد السليمة أصلًا.
0060 يبقى كما هو.
"""

import importlib

from django.db import migrations

_seed = importlib.import_module("hr.migrations.0060_seed_egypt_tax_table_175_2023")


def seed_both_versions(apps, schema_editor):
    _seed.seed_egypt_tax_table_175_2023(apps, schema_editor)


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0060_seed_egypt_tax_table_175_2023"),
    ]

    operations = [
        migrations.RunPython(seed_both_versions, noop),
    ]
