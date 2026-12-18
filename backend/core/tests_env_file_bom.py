"""ملف `.env` المحفوظ بـBOM من Notepad لازم يُقرأ صح.

عميل يحفظ `.env` كـ«UTF-8 with BOM» كان أول مفتاح يستلم البايت الزائد
(\\ufeffDATABASE_URL) فيصير اسمًا غير معروف، والبرنامج يبلّغ أن DATABASE_URL
مفقود وهو مكتوب أمامه. القراءة بـutf-8-sig تحل الحالتين.
"""

import os
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from erp_v3.settings import _load_env_file


class EnvFileBomTests(SimpleTestCase):
    def test_bom_prefixed_env_file_loads_first_key(self):
        key = "ERP_TEST_BOM_KEY_9F1"
        os.environ.pop(key, None)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(b"\xef\xbb\xbf" + f"{key}=present\n".encode())
            _load_env_file(path)
        self.assertEqual(os.environ.get(key), "present")
        os.environ.pop(key, None)

    def test_plain_env_file_still_loads(self):
        key = "ERP_TEST_PLAIN_KEY_9F1"
        os.environ.pop(key, None)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(f"{key}=plain\n", encoding="utf-8")
            _load_env_file(path)
        self.assertEqual(os.environ.get(key), "plain")
        os.environ.pop(key, None)
