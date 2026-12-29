"""منخفض ٢ (تقرير المراجعة العميقة ٢٦/١٢): صفحة حجب الترخيص بنص تقني خام.

كانت صفحة الرفض تعرض رمز الحالة كما هو (`missing`، `clock`، `error`) في سطر
«رمز الحالة»، وهو نص لا يقول للعميل شيئًا. الآن تُعرض تسمية عربية قصيرة،
ويبقى الرمز التقني في ترويسة X-License-Reason للمراقبة.
"""

from django.test import RequestFactory, SimpleTestCase

from core import license_gate


class LicenseRejectPageMessageTests(SimpleTestCase):
    def _page(self, reason, message):
        request = RequestFactory().post("/some/page/", HTTP_ACCEPT="text/html")
        status = {"ok": False, "read_only": True, "reason": reason, "message": message}
        return license_gate.read_only_response(request, status).content.decode("utf-8")

    def test_missing_license_page_shows_arabic_label_not_the_raw_code(self):
        page = self._page("missing", "لا يوجد ترخيص على هذا الجهاز")
        self.assertIn("لا يوجد ترخيص على هذا الجهاز", page)
        self.assertNotIn("رمز الحالة: missing", page)
        self.assertNotIn("reason:", page)

    def test_clock_skew_page_shows_arabic_label(self):
        page = self._page("clock", "ساعة الجهاز عادت للخلف — فُرض وضع القراءة فقط")
        self.assertIn("ساعة الجهاز غير مضبوطة", page)
        self.assertNotIn("رمز الحالة: clock", page)

    def test_unknown_reason_falls_back_to_a_plain_arabic_label(self):
        page = self._page("weird_future_reason", "الترخيص غير سليم")
        self.assertIn("رمز الحالة: الترخيص غير سليم", page)
        self.assertNotIn("weird_future_reason", page)
