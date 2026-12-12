"""اختبارات خدمة الواجهة المبنية من الخلفية (core/spa.py) — وضع حزمة العميل.

لا تحتاج قاعدة بيانات (SimpleTestCase): المنطق كله مسارات ملفات وترويسات.
"""

import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from core.spa import resolve_target

_INDEX = '<!doctype html><html dir="rtl"><body>ERP-v3</body></html>'


class _DistTreeMixin:
    """شجرة واجهة مبنية مصغّرة: index.html + assets + ملف جذر."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        (self.root / "index.html").write_text(_INDEX, encoding="utf-8")
        (self.root / "assets").mkdir()
        (self.root / "assets" / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
        (self.root / "favicon.svg").write_text("<svg/>", encoding="utf-8")


class SpaPathTests(_DistTreeMixin, SimpleTestCase):
    """منطق المسارات: لا خروج عن الجذر، ولا ملف غير موجود."""

    def test_assets_and_root_files_resolve(self):
        self.assertEqual(
            resolve_target(self.root, "assets/app-abc123.js"),
            (self.root / "assets" / "app-abc123.js").resolve(),
        )
        self.assertIsNotNone(resolve_target(self.root, "favicon.svg"))
        self.assertIsNotNone(resolve_target(self.root, "/favicon.svg"))

    def test_client_routes_fall_back_to_index(self):
        for rel in ("", "/", "invoices", "invoices/42", "assets/", "missing.js", "a//b"):
            with self.subTest(rel=rel):
                self.assertIsNone(resolve_target(self.root, rel))

    def test_traversal_rejected(self):
        outside = self.root.parent / "erp-v3-spa-outside.txt"
        outside.write_text("secret", encoding="utf-8")
        self.addCleanup(outside.unlink)
        for rel in (
            "../erp-v3-spa-outside.txt",
            "assets/../../erp-v3-spa-outside.txt",
            "/../erp-v3-spa-outside.txt",
            "..%2Ferp-v3-spa-outside.txt",
        ):
            with self.subTest(rel=rel):
                self.assertIsNone(resolve_target(self.root, rel))


class SpaServingTests(_DistTreeMixin, SimpleTestCase):
    """الاستجابة عبر الـ URLConf: index.html للمسارات، والملفات كما هي."""

    # الطلب يمرّ على وسائط التطبيق (الترخيص/التدقيق) وبعضها يلمس قاعدة
    # البيانات، وSimpleTestCase يمنع ذلك افتراضيًا — نسمح به هنا صراحةً.
    databases = {"default"}

    def test_404_when_not_configured(self):
        with override_settings(FRONTEND_DIST=""):
            self.assertEqual(self.client.get("/").status_code, 404)

    def test_index_for_root_and_client_routes(self):
        with override_settings(FRONTEND_DIST=str(self.root)):
            for url in ("/", "/invoices/42", "/sales/new"):
                with self.subTest(url=url):
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")
                    self.assertIn("ERP-v3", response.content.decode("utf-8"))
                    self.assertEqual(response["Cache-Control"], "no-store")

    def test_asset_cached_immutably(self):
        with override_settings(FRONTEND_DIST=str(self.root)):
            response = self.client.get("/assets/app-abc123.js")
            self.assertEqual(response.status_code, 200)
            self.assertIn("javascript", response["Content-Type"])
            self.assertEqual(response["Cache-Control"], "public, max-age=31536000, immutable")
            self.assertEqual(b"".join(response.streaming_content), b"console.log(1)")

    def test_api_not_swallowed_by_spa(self):
        with override_settings(FRONTEND_DIST=str(self.root)):
            response = self.client.get("/api/does-not-exist/")
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("ERP-v3", response.content.decode("utf-8", "ignore"))
