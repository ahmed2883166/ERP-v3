"""قاعدة التكرار: أي تقرير مالي جديد لازم معاه تست سيناريو تكرار.

الوعد لأحمد (٢٩/١٢/٢٠٢٦): سيناريو التكرار — ٢ مكوّن من نفس النوع · ٢ دورة
مكررة · موظف في فرعين — تست إجباري لأي شاشة أو تقرير مالي جديد، مش نصيحة.

القاعدة هنا آلية: تُقرأ أسماء الدوال العامة في ``reports/services.py``، وكل
دالة جديدة لازم تكون في ``DUPLICATION_TESTS`` بتست موجود فعلًا. التقرير
القديم (``BASELINE``) مثبّت كما هو فلا نطلب تغطية رجعية.
"""

import ast
import importlib
import inspect
from pathlib import Path

from django.test import SimpleTestCase

from reports.duplication_registry import BASELINE, DUPLICATION_TESTS

SERVICES_PATH = Path(__file__).resolve().parent / "services.py"


def public_report_functions():
    """أسماء الدوال العامة (غير الخاصة) في reports/services.py."""
    tree = ast.parse(SERVICES_PATH.read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}


class DuplicationRuleTests(SimpleTestCase):
    def test_every_new_report_has_a_duplication_test(self):
        """تقرير جديد بلا تسجيل = فشل الرن، وليس ملاحظة في مراجعة."""
        functions = public_report_functions()
        registered = set(DUPLICATION_TESTS) | set(BASELINE)
        missing = sorted(functions - registered)
        self.assertEqual(
            missing,
            [],
            "تقارير مالية جديدة بلا تست سيناريو تكرار: "
            + ", ".join(missing)
            + " — سجّلها في reports/duplication_registry.py مع تست يغطي "
            "(٢ مكوّن من نفس النوع · ٢ دورة مكررة · موظف في فرعين) حيث ينطبق.",
        )

    def test_registered_reports_still_exist(self):
        """سجل يشير لتقرير انحذف أو اتغيّر اسمه يبقى سجلًا كاذبًا."""
        functions = public_report_functions()
        stale = sorted((set(DUPLICATION_TESTS) | set(BASELINE)) - functions)
        self.assertEqual(stale, [], "سجل التكرار يشير إلى تقارير غير موجودة: " + ", ".join(stale))

    def test_registered_tests_exist_and_name_the_duplication_case(self):
        """كل تست مسجَّل موجود فعلًا، ووثّق سيناريو التكرار اللي بيحميه."""
        for report, dotted in DUPLICATION_TESTS.items():
            module_path, class_name, test_name = dotted.rsplit(".", 2)
            module = importlib.import_module(module_path)
            klass = getattr(module, class_name)
            method = getattr(klass, test_name, None)
            self.assertIsNotNone(method, f"{report}: التست {dotted} غير موجود.")
            self.assertTrue(test_name.startswith("test_"), f"{report}: {dotted} ليس تستًا.")
            doc = inspect.getdoc(method) or ""
            self.assertIn(
                "تكرار",
                doc,
                f"{report}: التست {dotted} لازم يوثّق سيناريو التكرار في docstring.",
            )

    def test_baseline_is_not_used_for_new_reports(self):
        """التقرير المسجَّل بتست تكرار لا يبقى في الـbaseline — لا ازدواج."""
        both = sorted(set(BASELINE) & set(DUPLICATION_TESTS))
        self.assertEqual(both, [], "تقرير في القائمتين معًا: " + ", ".join(both))
