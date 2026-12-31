"""الاعتماد على ترحيل محدد لا على آخر ترحيل في تطبيق آخر.

`("app", "__latest__")` يربط ترحيلًا بحالة تطبيق آخر وقت كتابته، فينكسر
`migrate` على أي نسخة عميل طبّقت الترحيل بالفعل حين يصلها ترحيل جديد في
التطبيق الآخر: `InconsistentMigrationHistory` قبل أن يُطبَّق أي شيء.
الاعتماد الصحيح هو الترحيل الذي ينشئ الجدول/الحقل الذي يستخدمه الترحيل.
"""

import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


def _latest_dependencies(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if "dependencies" not in targets or not isinstance(node.value, (ast.List, ast.Tuple)):
            continue
        for item in node.value.elts:
            if not isinstance(item, (ast.Tuple, ast.List)):
                continue
            values = [e.value for e in item.elts if isinstance(e, ast.Constant)]
            if "__latest__" in values:
                return True
    return False


class MigrationDependenciesTests(SimpleTestCase):
    def test_no_migration_depends_on_latest(self):
        offenders = [
            path.relative_to(settings.BASE_DIR).as_posix()
            for path in sorted(Path(settings.BASE_DIR).glob("*/migrations/*.py"))
            if _latest_dependencies(path)
        ]
        self.assertEqual(offenders, [], f"ترحيلات تعتمد على __latest__: {offenders}")
