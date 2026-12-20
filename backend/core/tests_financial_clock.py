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

import io
import re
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

PATTERN = re.compile(r"timezone\.localdate\(\)|\bdate\.today\(\)|\bdatetime\.now\(\)")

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
            for number, line in enumerate(text.splitlines(), start=1):
                if PATTERN.search(line) and "clock_today" not in line:
                    offenders.append(f"{relative}:{number}: {line.strip()}")
        self.assertEqual(offenders, [], "تواريخ مالية تُقرأ من ساعة النظام بدل core.clock:\n" + "\n".join(offenders))

    def test_clock_today_is_imported_wherever_it_is_used(self):
        missing = []
        for relative, path in _source_files():
            text = io.open(path, encoding="utf-8").read()
            if "clock_today(" in text and "from core.clock import today as clock_today" not in text:
                missing.append(relative)
        self.assertEqual(missing, [], f"ملفات تستخدم clock_today بلا استيراد: {missing}")
