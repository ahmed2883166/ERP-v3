"""كل بند قائمة يعيده الخادم لازم يكون مسجّلًا في KNOWN_ROUTES بالواجهة.

`nav.ts` يخفي أي مسار غير مسجّل في `KNOWN_ROUTES`، فبند موجود في
`module_meta` ومساره مبني في `App.tsx` كان يختفي من القائمة بلا أي خطأ:
حصل مع «الأقساط» و«المبادلات» (تجارة السيارات) و«فقد المواد» و«تكاليف
الموارد» (المقاولات). الاختبار يقارن قوائم السجل نفسه بالقائمة المسجّلة،
فأي بند جديد يُنسى تسجيله يسقط هنا بدل ما يختفي من شاشة المستخدم.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from modules.registry import REGISTRY

NAV_TS = Path(settings.BASE_DIR).parent / "frontend" / "src" / "nav.ts"


class NavKnownRoutesTests(SimpleTestCase):
    def test_every_menu_path_is_registered_in_known_routes(self):
        source = NAV_TS.read_text(encoding="utf-8")
        # جسم KNOWN_ROUTES وحده: من `new Set([` إلى أول `]);` بعده.
        body = source.split("export const KNOWN_ROUTES", 1)[1].split("]);", 1)[0]
        known = set(re.findall(r'"(/[^"]*)"', body))
        self.assertIn("/", known, "تعذّر قراءة KNOWN_ROUTES من nav.ts")

        hidden = sorted(
            f"{entry['code']}: {menu['path']}"
            for entry in REGISTRY
            for menu in (entry.get("menus") or [])
            if menu.get("path") and menu["path"] not in known
        )
        self.assertEqual(
            hidden,
            [],
            "بند قائمة غير مسجّل في KNOWN_ROUTES يختفي من القائمة الجانبية: " + ", ".join(hidden),
        )
