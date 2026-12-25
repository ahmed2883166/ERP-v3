"""مراجعة 16 ديسمبر — البند ٩١: لا صلاحية مزروعة بلا فحص.

الحارس: كل (موديول، إجراء) في `PER_MODULE_ACTIONS` لا بد أن يُفحص فعلًا —
إما في كود الخادم (`("module", "action")` أو `"module:action"`)، أو في حارس
مسارات الواجهة عبر `${module}:view` (قائمة صريحة أدناه). أي صلاحية ميتة
جديدة تُفشل هذا الاختبار بدل أن تُوهم حاملها بأنها تحمي شيئًا.
"""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from permissions.services import ADMIN_ONLY_GRANTS, PER_MODULE_ACTIONS

BACKEND = Path(settings.BASE_DIR)
FRONTEND = BACKEND.parent / "frontend" / "src"

# بوابات القائمة في الواجهة: تفحص `${module}:view` ديناميكيًا (nav.ts/App.tsx)،
# فلا تظهر كسلسلة صريحة في كود الخادم.
NAV_GATE = {("modules", "view"), ("integrations", "view")}


def _code_text(paths):
    chunks = []
    for path in paths:
        try:
            chunks.append(path.read_text(encoding="utf-8"))
        except OSError:
            continue
    return "\n".join(chunks)


def _backend_text():
    files = [
        p
        for p in BACKEND.glob("**/*.py")
        if "/migrations/" not in str(p) and "/tests" not in str(p) and "__pycache__" not in str(p)
    ]
    return _code_text(files)


def _frontend_text():
    if not FRONTEND.exists():
        return ""
    return _code_text(FRONTEND.glob("**/*.ts*"))


class SeededPermissionIsLiveTests(SimpleTestCase):
    def test_every_seeded_permission_is_checked_somewhere(self):
        backend = _backend_text()
        frontend = _frontend_text()
        dead = []
        for module, actions in PER_MODULE_ACTIONS.items():
            for action in actions:
                if (module, action) in NAV_GATE:
                    continue
                pair = f'"{module}", "{action}"'
                colon = f'"{module}:{action}"'
                if pair in backend or colon in backend or colon in frontend:
                    continue
                dead.append(f"{module}:{action}")
        self.assertEqual(dead, [], f"صلاحيات مزروعة لا يفحصها أي مسار: {dead}")

    def test_nav_gate_permissions_are_still_needed_by_the_frontend(self):
        """`${module}:view` بوابة ديناميكية: لو اختفت من الواجهة صارت ميتة."""
        frontend = _frontend_text()
        self.assertIn(":view", frontend)
        for module, action in NAV_GATE:
            self.assertEqual(action, "view")
            self.assertIn(f"{module}", frontend, f"لا أثر للموديول {module} في الواجهة")

    def test_modules_manage_is_seeded_and_admin_only(self):
        """٢٣ ديسمبر: `modules:manage` صارت مطلوبة فعلًا بمسارات التفعيل.

        كانت مرفوضة قبل كده لأن مفيش مسار بيفحصها فكانت صلاحية ميتة؛
        المسارات التلاتة بقت تحرسها (modules/views.py)، فهي حيّة الآن
        ومقصورة على المدير العام زي باقي الصلاحيات الحساسة.
        """
        self.assertIn("manage", PER_MODULE_ACTIONS.get("modules", []))
        self.assertIn("modules:manage", ADMIN_ONLY_GRANTS)
