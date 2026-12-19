# -*- coding: utf-8 -*-
"""قائمة تحقق التشغيل على ويندوز: موجودة، مرتّبة، وتذكر الرسائل التي تُعرف بها الخطوة.

الغرض من الفحص: لو حُذفت خطوة أو أُعيد ترتيبها، لا يعود أحمر الـworkflow يدلّ
على الخطوة التي فشلت.
"""

import pathlib
import re
import unittest

HERE = pathlib.Path(__file__).resolve().parent
CHECKLIST = HERE / "WINDOWS-RUNTIME-CHECKLIST-AR.md"


def text():
    return CHECKLIST.read_text(encoding="utf-8")


class WindowsChecklistTests(unittest.TestCase):
    def test_exists(self):
        self.assertTrue(CHECKLIST.is_file(), "قائمة التحقق مفقودة")

    def test_steps_are_numbered_and_ordered(self):
        numbers = [int(m) for m in re.findall(r"(?m)^## (\d+)\)", text())]
        self.assertEqual(numbers, sorted(numbers), "الخطوات لازم تبقى بالترتيب")
        self.assertEqual(numbers, list(range(1, 16)), "عدد الخطوات تغيّر: %s" % numbers)

    def test_each_risky_step_states_its_expected_message(self):
        body = text()
        expected = [
            "توقف التثبيت: المنفذ 8000 مستخدم بالفعل بواسطة",
            "توقف التثبيت: المنفذ 8000 محتجز بواسطة النظام",
            "توقف التثبيت: قاعدة البيانات لا تستجيب على",
            "الخادم لم يبدأ خلال 45 ثانية",
            "لن أحذف قاعدة بيانات لا نسخة لها",
            "اسم قاعدة البيانات غير مطابق",
            "حُذفت قاعدة البيانات",
            "لا يمكن حذف قاعدة البيانات بلا تأكيد مكتوب",
            "تعذّر فتح Windows Terminal",
            "مطابقة تامة",
            "النتيجة: نجاح",
        ]
        for needle in expected:
            with self.subTest(message=needle):
                self.assertIn(needle, body, "رسالة متوقعة مفقودة من القائمة: %s" % needle)

    def test_licence_read_only_is_part_of_the_run(self):
        body = text()
        self.assertIn("وضع القراءة فقط", body)
        self.assertIn("النسخ الاحتياطي يعمل", body)

    def test_reinstall_keeps_env_unchanged(self):
        self.assertIn("بصمة `.env` قبل وبعد متطابقة", text())

    def test_limits_are_stated(self):
        body = text()
        self.assertIn("SmartScreen", body, "قيد التوقيع لازم يُذكر")
        self.assertIn("Docker", body, "مسار Docker خارج نطاق هذه القائمة ويُقال")


if __name__ == "__main__":
    unittest.main(verbosity=2)
