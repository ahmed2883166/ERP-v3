"""الميجريشن الأخيرة لـ AuditLog.action تحمل اتحاد كل القيم.

كل وكيل تدقيق وسّع choices في ميجريشن 0009 خاصة به؛ AlterField الثاني على
الحقل نفسه يمسح اختيارات الأول بصمت. هذا الاختبار يقرأ choices من آخر
ميجريشن تغيّر الحقل ويتأكد أنها مطابقة للنموذج وتحوي كل القيم المضافة.
"""

import importlib
import pkgutil

from django.db import migrations
from django.test import SimpleTestCase

import audit.migrations as audit_migrations
from audit.models import AuditLog

EXPECTED_ADDED_ACTIONS = {
    "calculate",
    "recalculate",
    "start",
    "send",
    "accept",
    "confirm",
    "convert",
}


def _last_action_choices():
    names = sorted(m.name for m in pkgutil.iter_modules(audit_migrations.__path__) if m.name[0].isdigit())
    last = None
    for name in names:
        module = importlib.import_module(f"audit.migrations.{name}")
        for op in module.Migration.operations:
            if isinstance(op, migrations.AlterField) and op.model_name == "auditlog" and op.name == "action":
                last = (name, list(op.field.choices))
    return last


class AuditActionChoicesMigrationTests(SimpleTestCase):
    def test_single_migration_per_number(self):
        numbers = [
            m.name.split("_", 1)[0] for m in pkgutil.iter_modules(audit_migrations.__path__) if m.name[0].isdigit()
        ]
        self.assertEqual(len(numbers), len(set(numbers)), "ميجريشنات audit بنفس الرقم")

    def test_latest_migration_choices_match_model_and_union(self):
        name, choices = _last_action_choices()
        self.assertEqual(choices, list(AuditLog.Action.choices), f"{name} لا يطابق النموذج")
        values = {value for value, _label in choices}
        self.assertLessEqual(EXPECTED_ADDED_ACTIONS, values)
