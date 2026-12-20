"""fixes25 G7: تاريخ المستند بتوقيت القاهرة لا ساعة الخادم (UTC)."""

import datetime
import pathlib
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from retail.tracking import _today


class LocalDateTests(SimpleTestCase):
    def test_after_midnight_cairo_is_next_day(self):
        # 23:30 UTC = 01:30 فجر اليوم التالي في القاهرة (UTC+2 شتاءً):
        # date.today()/now().date() على خادم UTC يعطيان أمس.
        fake_now = datetime.datetime(2027, 1, 1, 23, 30, tzinfo=datetime.timezone.utc)
        with patch("django.utils.timezone.now", return_value=fake_now):
            self.assertEqual(timezone.localdate(), datetime.date(2027, 1, 2))
            self.assertEqual(_today(), datetime.date(2027, 1, 2))

    # مجلدات ليست كود المشروع: بيئة افتراضية، حزم مثبَّتة، مخرجات بناء،
    # ونسخة git. بلا استثنائها يقيس الماسح شجرة جهاز المطوّر لا الكود،
    # فيمرّ في CI ويفشل عند أي حد عنده .venv داخل المجلد.
    SKIP_DIRS = {".venv", "venv", "env", "node_modules", "site-packages", "build", "dist", ".git", "__pycache__"}

    def test_no_server_date_in_production_code(self):
        backend = pathlib.Path(__file__).resolve().parent.parent
        offenders = []
        for path in backend.rglob("*.py"):
            if self.SKIP_DIRS & set(path.parts) or "migrations" in path.parts or path.name.startswith("tests"):
                continue
            text = path.read_text(encoding="utf-8")
            if "date.today()" in text or "timezone.now().date()" in text:
                offenders.append(str(path.relative_to(backend)))
        self.assertEqual(offenders, [])
