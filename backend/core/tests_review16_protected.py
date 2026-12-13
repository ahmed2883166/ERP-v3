"""مراجعة 2026-12-13 — القسم الخامس/ثانيًا، البند 15:
حذف مستند محمي بـPROTECT كان يرد 500 بدل 400 برسالة عربية.
"""

from django.db.models.deletion import ProtectedError
from django.test import TestCase

from core.exceptions import erp_exception_handler


class ProtectedErrorHandlerTests(TestCase):
    def test_protected_error_becomes_400(self):
        response = erp_exception_handler(ProtectedError("محذوف", []), {})
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 400)
        self.assertIn("detail", response.data)
