"""حارس: كل تطبيق عنده اختبارات لا بد أن يكون في شارد CI، ولا أكشن باسم
يحجب طريقة DRF الداخلية.

السبب: موديول `foreigntrade` كامل (٤٠٧ سطر اختبارات) عاش خارج أي شارد،
وأكشن اسمه `dispatch` كان يحجب `ViewSet.dispatch` فيرمي كل طلب على
`/api/foreigntrade/shipments/`. الغلطتان صامتتان: لا شيء يفشل، الشارد
ببساطة لا يشغّل الاختبارات، والاسم يظل يعمل حتى يصل أول طلب.
"""

import ast
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BACKEND = Path(settings.BASE_DIR)
WORKFLOW = BACKEND.parent / ".github" / "workflows" / "ci.yml"

# أسماء طرق DRF التي تستدعيها البنية نفسها (لا الـrouter): تسمية أكشن بها
# تحجبها على مستوى الكلاس فتُمرَّر WSGIRequest بدل self.
RESERVED_METHODS = {
    "dispatch",
    "initial",
    "finalize_response",
    "initialize_request",
    "perform_authentication",
    "check_permissions",
    "check_object_permissions",
    "as_view",
    "handle_exception",
}

# أدوات ومجلدات ليست تطبيقات Django.
NOT_APPS = {"erp_v3", "scripts", "media", "static", "staticfiles", "templates", "logs", "locale"}


def _sharded_apps():
    text = WORKFLOW.read_text(encoding="utf-8")
    apps = []
    # الشظايا بقت تُبنى من job shard_matrix بصيغة {"apps": "..."} — النمط
    # يقبل الصيغتين (YAML خام وJSON داخل الوركفلو) عشان الحارس يفضل شغّال.
    for match in re.finditer(r'apps"?\s*:\s*"([^"]+)"', text):
        apps.extend(match.group(1).split())
    return set(apps)


def _apps_with_tests():
    found = set()
    for path in BACKEND.iterdir():
        if not path.is_dir() or path.name in NOT_APPS or path.name.startswith(("_", ".")):
            continue
        if not (path / "apps.py").exists():
            continue
        if list(path.glob("tests*.py")):
            found.add(path.name)
    return found


class CiShardCoverageTests(SimpleTestCase):
    def test_every_app_with_tests_runs_in_a_ci_shard(self):
        missing = sorted(_apps_with_tests() - _sharded_apps())
        self.assertEqual(missing, [], f"تطبيقات لها اختبارات ولا شارد يشغّلها: {missing}")

    def test_every_sharded_app_exists(self):
        unknown = sorted(_sharded_apps() - {p.name for p in BACKEND.iterdir() if p.is_dir()})
        self.assertEqual(unknown, [], f"شارد يشير إلى تطبيقات غير موجودة: {unknown}")


class ViewSetMethodNameTests(SimpleTestCase):
    def test_no_viewset_method_shadows_a_drf_internal(self):
        offenders = []
        for path in BACKEND.glob("*/views*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                bases = " ".join(ast.unparse(base) for base in node.bases)
                if "View" not in bases:
                    continue
                for item in node.body:
                    if not isinstance(item, ast.FunctionDef) or item.name not in RESERVED_METHODS:
                        continue
                    # تجاوز خطّاف DRF مشروع إذا نادى super()؛ الحجب الحقيقي هو
                    # أكشن بنفس الاسم (لا super، ولا يقصد تجاوز الخطّاف أصلًا).
                    body = ast.unparse(item)
                    if item.name != "dispatch" and f"super().{item.name}(" in body:
                        continue
                    offenders.append(f"{path.name}:{item.lineno} {node.name}.{item.name}")
        self.assertEqual(offenders, [], f"أسماء تحجب طرق DRF الداخلية: {offenders}")
