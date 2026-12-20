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
WORKFLOW_DIR = BACKEND.parent / ".github" / "workflows"
# الـworkflow اتقسم إلى ملفين (main لا يُلغى + فرع يلغي رنّه) في #547،
# والحارس فضل بيقرأ ci.yml المحذوف فوقع بـFileNotFoundError بدل ما يفحص.
WORKFLOWS = ("ci-main.yml", "ci-branch.yml")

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


def _workflow_texts():
    """نصوص ملفات الـworkflow الموجودة فعلًا — ورسالة واضحة لو مفيش ولا واحد.

    حارس يقرأ ملفًا واحدًا محذوفًا يسقط بـFileNotFoundError بلا رسالة تفهم
    السبب، ويبقى معطّلًا بصمت. هنا الغياب نفسه فشل صريح: بلا مصدر شظايا ما
    فيش ضمان إن أي تطبيق بيتشغّل في CI.
    """
    texts = {}
    for name in WORKFLOWS:
        path = WORKFLOW_DIR / name
        if path.exists():
            texts[name] = path.read_text(encoding="utf-8")
    if not texts:
        raise AssertionError(
            f"ملفات الـworkflow مش موجودة في {WORKFLOW_DIR}: {'، '.join(WORKFLOWS)} — "
            "حارس تغطية الشظايا بلا مصدر، فلا يضمن إن أي تطبيق بيتشغّل في CI."
        )
    return texts


def _sharded_apps():
    apps = []
    # الشظايا تُبنى من job shard_matrix بصيغة {"apps": "..."} — النمط يقبل
    # الصيغتين (YAML خام وJSON داخل الوركفلو)، ويُجمع من كل ملفات الـworkflow
    # لأن الشظايا موزّعة على أكتر من ملف بعد #547.
    for text in _workflow_texts().values():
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
    def test_workflow_files_exist(self):
        """مصدر الشظايا موجود — وإلا الحارس معطّل بلا أن يشتكي."""
        texts = _workflow_texts()
        self.assertTrue(texts, f"مفيش أي ملف من {WORKFLOWS} في {WORKFLOW_DIR}")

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
