"""بنود مراجعة ٢٢ ديسمبر: وحدة الترخيص، علم الاختبار، جسم الطلب، ساعة الترخيص."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from core import license_gate
from core.models import User
from core.services import create_company_with_setup
from permissions.permissions import ModulePermission


class WriteOnlyApiView(APIView):
    """APIView كاتبة بلا action — مثل تسجيل CSID في المزامنة الضريبية."""

    permission_map = {"post": ("retail", "post")}

    def post(self, request):
        return Response({})


class LicenseModuleCodeTests(SimpleTestCase):
    def test_write_only_api_view_returns_module_code(self):
        request = APIRequestFactory().post("/api/x/")
        self.assertEqual(ModulePermission._license_module_code(request, WriteOnlyApiView()), "retail")

    def test_semantic_view_key_still_works(self):
        class SemanticView(APIView):
            permission_map = {"view": ("reports", "view")}

        request = APIRequestFactory().get("/api/x/")
        self.assertEqual(ModulePermission._license_module_code(request, SemanticView()), "reports")

    def test_view_without_map_has_no_module(self):
        class PlainView(APIView):
            pass

        request = APIRequestFactory().post("/api/x/")
        self.assertIsNone(ModulePermission._license_module_code(request, PlainView()))


class SkipReasonTests(SimpleTestCase):
    def test_non_first_test_argument_does_not_disable_gate(self):
        """وسيط 'test' في غير موضعه لا يُسقط بوابة الترخيص في حزمة عميل."""
        argv = ["gunicorn", "-c", "gunicorn.conf.py", "erp_v3.wsgi:application", "test"]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(license_gate.settings, "TESTING", False),
            mock.patch.dict("os.environ", {"ERP_CLIENT_PACKAGE": "1"}),
        ):
            self.assertEqual(license_gate.skip_reason(), "")

    def test_manage_py_test_still_skips_gate(self):
        with (
            mock.patch.object(sys, "argv", ["manage.py", "test"]),
            mock.patch.object(license_gate.settings, "TESTING", False),
        ):
            self.assertEqual(license_gate.skip_reason(), "testing")


class CompanyFromRequestTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الاختبار")
        self.user = User.objects.create_superuser(
            username="root-dec22", email="root-dec22@example.com", password="Pass-1234-x"
        )
        self.user.company = self.company
        self.user.save(update_fields=["company"])

    def _company_from(self, data):
        raw = APIRequestFactory().post("/api/x/", data=data, format="json")
        # محلّل صريح: Request بلا parsers يرفع UnsupportedMediaType عند قراءة .data.
        request = Request(raw, parsers=[JSONParser()])
        request.user = self.user
        return ModulePermission._company(request)

    def test_list_body_does_not_raise(self):
        self.assertEqual(self._company_from(["a"]), self.company)

    def test_non_numeric_company_falls_back_to_user_company(self):
        self.assertEqual(self._company_from({"company": "abc"}), self.company)

    def test_numeric_company_is_resolved(self):
        self.assertEqual(self._company_from({"company": str(self.company.pk)}), self.company)


class LicenseEvaluateClockTests(SimpleTestCase):
    def test_evaluate_uses_program_clock_today(self):
        fake = SimpleNamespace(ok=False, reason="missing", message="لا يوجد ترخيص", license=None)
        with (
            mock.patch("core.license_gate.licensing.evaluate_file", return_value=fake) as evaluate,
            mock.patch("core.license_gate.clock_today", return_value=date(2026, 12, 22)),
        ):
            license_gate._evaluate(Path("/tmp/does-not-exist-license.json"))
        self.assertEqual(evaluate.call_args.kwargs.get("today"), date(2026, 12, 22))
