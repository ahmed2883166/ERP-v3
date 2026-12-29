"""كل نداء API في الواجهة لازم يكون له مسار مسجّل في urls.py الباك إند.

الدفعة الأخيرة دخلت فيها شاشات كاملة (تقرير الأجر التأميني، كشف توقيعات
العطلات) بواجهة وراوت في `App.tsx` و`nav.ts`، لكن مسار الباك إند وقع في
الدمج — فالشاشة ظهرت للمستخدم ببانر «خطأ 404» وجدول فاضي، وده مااتكشفش في
CI لأن ولا تست بيقارن نداءات الواجهة بجدول المسارات.

الفحص يقرأ كل نداء `apiGet/apiPost/apiPut/apiPatch/apiDelete` في
`frontend/src`، وياخد البادئة الحرفية للمسار (`/reports/...` أو `/hr/...`)
قبل أي `${`، ثم يحلّها بـ`resolve`. أي بادئة مش موجودة في `urls.py` تسقط هنا.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

FRONTEND = Path(settings.BASE_DIR).parent / "frontend" / "src"

API_CALL = re.compile(r"api(?:Get|Post|Put|Patch|Delete)\s*(?:<[^>]*>)?\s*\(\s*`(/(?:reports|hr)/[^`]*)`")
LITERAL_PREFIX = re.compile(r"^(/(?:reports|hr)/[A-Za-z0-9_\-]+)")


def frontend_api_prefixes():
    found = {}
    for path in FRONTEND.rglob("*.ts*"):
        if "node_modules" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in API_CALL.findall(text):
            match = LITERAL_PREFIX.match(raw)
            if not match:
                continue
            found.setdefault(match.group(1), set()).add(str(path.relative_to(FRONTEND)))
    return found


class FrontendApiRoutesExistTest(SimpleTestCase):
    def test_every_frontend_api_prefix_resolves(self):
        prefixes = frontend_api_prefixes()
        self.assertGreater(len(prefixes), 50, "لم يتم العثور على نداءات كافية")

        missing = {}
        for prefix, sources in sorted(prefixes.items()):
            if self._resolves(prefix):
                continue
            missing[prefix] = sorted(sources)

        self.assertEqual(
            missing,
            {},
            "نداءات واجهة على مسارات غير موجودة في urls.py:\n"
            + "\n".join(f"{p}  ←  {', '.join(s)}" for p, s in missing.items()),
        )

    @staticmethod
    def _resolves(prefix):
        # نداءات الواجهة تحت /api، والـSPA catch-all بيبلع أي مسار غلط،
        # فلازم الحل يبقى على /api صريح.
        base = "/api" + prefix
        for candidate in (base + "/", base):
            try:
                resolve(candidate)
            except Resolver404:
                continue
            return True
        return False
