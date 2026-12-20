"""توحيد «النهاردة»: لا تاريخ مالي يُقرأ من ساعة النظام مباشرة.

كل تاريخ مالي (تاريخ قيد، حركة خزينة، مستند، إجراء) يُقرأ من
`core.clock.today` وحده، وإلا انكسر أي تشغيل بساعة موحَّدة
(`override_settings(TEST_TODAY=...)`) — وهو ما وقع فعلًا: عكس التحصيل في
المقاولات كان يسجّل الحركة بتاريخ اليوم الحقيقي وحارس «التاريخ المستقبلي»
يقرأ ساعة البرنامج، فيرفض العكس.

الاختبار يمسح شجرة المصدر (لا قائمة يدوية) ويفشل على أي
`timezone.localdate()` أو `date.today()` تعود في كود مالي، ما عدا
الاستثناءات المكتوبة هنا بسببها (ترخيص، نسخ احتياطي، بيانات تجريبية،
أسماء ملفات تصدير).
"""

import ast
import io
from pathlib import Path

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parent.parent

# ملفات ليست تواريخها مالية: صلاحية الترخيص تُقاس بالوقت الحقيقي، واسم ملف
# النسخة/التصدير والبيانات التجريبية ليست مستندات.
EXEMPT_FILES = {
    "core/entitlements.py",
    "core/licensing.py",
    "backup/company_restore.py",
    "backup/company_backup.py",
    "core/management/commands/seed_demo.py",
    "core/management/commands/seed_screens.py",
    "reports/exporting.py",
}

# أسماء الدوال التي تقرأ ساعة النظام — تُطابق على **الكود** لا على النص:
# تعليق أو docstring فيه الاسم ليس قراءة، وحارس يقرأ التعليقات يُتحايل عليه
# بتغيير صياغة التعليق (وقع فعلًا).
CLOCK_CALLS = ("timezone.localdate", "date.today", "datetime.now")


def _dotted(node):
    """الاسم النقطي لاستدعاء: ``timezone.localdate`` من عقدة AST."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _offenders(relative, source):
    """مواضع قراءة ساعة النظام في كود المصدر — بلا تعليقات ولا نصوص.

    تُعيد أزواج (رقم السطر، الاسم) بترتيب السطور.
    """
    tree = ast.parse(source, filename=relative)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        # ``timezone.localdate(value)`` تحويل وقت إلى تاريخ في التوقيت المحلي،
        # ليست قراءة لساعة النظام. القراءة هي النداء **بلا وسائط**.
        if node.args or node.keywords:
            continue
        name = _dotted(node.func) or ""
        if name.endswith(CLOCK_CALLS):
            found.append((node.lineno, name))
    return sorted(found)


# موديولات مالية اتلمست في المسح — تُذكر صراحةً ليظهر أي تراجع في أيٍّ منها.
FINANCIAL_MODULES = (
    "accounting",
    "accruals",
    "alerts",
    "assets",
    "cartrade",
    "cash_commitments",
    "cheques",
    "contracting",
    "currency",
    "custody",
    "foreigntrade",
    "hr",
    "integrations",
    "logistics",
    "medical",
    "partners",
    "petty_cash",
    "price_lists",
    "purchasing",
    "reports",
    "restaurant",
    "retail",
    "services",
    "tax",
    "treasury",
    "warehouses",
)


def _source_files():
    for module in FINANCIAL_MODULES:
        for path in sorted((BACKEND / module).rglob("*.py")):
            relative = path.relative_to(BACKEND).as_posix()
            if "/migrations/" in relative or path.name.startswith("tests"):
                continue
            if relative in EXEMPT_FILES:
                continue
            yield relative, path


class FinancialClockSweepTests(SimpleTestCase):
    def test_no_financial_module_reads_the_system_clock_for_a_date(self):
        offenders = []
        for relative, path in _source_files():
            text = io.open(path, encoding="utf-8").read()
            lines = text.splitlines()
            for number, name in _offenders(relative, text):
                source_line = lines[number - 1].strip() if number <= len(lines) else ""
                offenders.append(f"{relative}:{number}: {source_line}")
        self.assertEqual(offenders, [], "تواريخ مالية تُقرأ من ساعة النظام بدل core.clock:\n" + "\n".join(offenders))

    def test_clock_today_is_imported_wherever_it_is_used(self):
        missing = []
        for relative, path in _source_files():
            text = io.open(path, encoding="utf-8").read()
            if "clock_today(" in text and "from core.clock import today as clock_today" not in text:
                missing.append(relative)
        self.assertEqual(missing, [], f"ملفات تستخدم clock_today بلا استيراد: {missing}")


class ClockSweepDetectionTests(SimpleTestCase):
    """الحارس نفسه: يقرأ الكود لا النص — والتعليق لا يُفشِل، والكود يُفشِل."""

    def test_a_comment_or_string_mentioning_the_system_clock_is_not_an_offender(self):
        source = (
            '"""تعليق توثيقي يذكر timezone.localdate() كممنوعة."""\n'
            "# timezone.localdate() ممنوعة بقاعدة الساعة الموحّدة.\n"
            'MESSAGE = "لا تستخدم timezone.localdate() هنا"\n'
            "value = 1\n"
        )
        self.assertEqual(_offenders("demo.py", source), [])

    def test_converting_a_datetime_with_localdate_is_not_an_offender(self):
        # ``timezone.localdate(ts)`` تحويل قيمة إلى تاريخ محلي — ليست قراءة ساعة.
        source = "from django.utils import timezone\nconverted = timezone.localdate(row.created_at)\n"
        self.assertEqual(_offenders("demo.py", source), [])

    def test_real_code_reading_the_system_clock_is_an_offender(self):
        source = (
            "from django.utils import timezone\n"
            "from datetime import date\n"
            "first = timezone.localdate()\n"
            "second = date.today()\n"
            "third = timezone.localdate() or 1\n"
        )
        self.assertEqual(
            _offenders("demo.py", source), [(3, "timezone.localdate"), (4, "date.today"), (5, "timezone.localdate")]
        )
