"""هـ١٦ — استيراد قيود اليومية من Excel: مسودة دائمًا، والمرجع لا يتكرر.

كل صف سطر قيد، وصفوف المرجع الواحد قيد واحد. القيد غير المتوازن أو بحساب
غير موجود أو بمرجع سبق استيراده يُرفض ويُدرَج في تقرير الأخطاء، وبقية
الملف يكمل. القيد المستورد **مسودة** بلا رقم ولا أثر في الدفاتر حتى
يراجعه المحاسب ويرحّله.
"""

import io

from django.test import TestCase
from openpyxl import Workbook

from accounting.models import JournalEntry
from import_export.services import read_workbook, run_import
from purchasing.tests import make_company

HEADERS = ["مرجع القيد", "التاريخ", "البيان", "كود الحساب", "مدين", "دائن"]
MAPPING = {
    "entry_ref": 0,
    "entry_date": 1,
    "description": 2,
    "account_code": 3,
    "debit": 4,
    "credit": 5,
}


def xlsx(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    buffer.name = "journals.xlsx"
    return buffer


class JournalImportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _run(self, rows, file_name="journals.xlsx"):
        _, parsed_rows = read_workbook(xlsx(rows))
        return run_import(
            "journal_entries",
            self.company,
            MAPPING,
            parsed_rows,
            branch=self.branch,
            actor=self.user,
            file_name=file_name,
        )

    def test_balanced_entry_becomes_one_draft(self):
        result = self._run(
            [
                ["ق-1", "2026-01-10", "إيداع رأس مال", "1100", 5000, 0],
                ["ق-1", "2026-01-10", "إيداع رأس مال", "3100", 0, 5000],
            ]
        )
        self.assertEqual(result["created"], 1, result)
        entry = JournalEntry.objects.get()
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)
        self.assertEqual(entry.number, "")
        self.assertEqual(entry.lines.count(), 2)

    def test_unbalanced_entry_is_refused(self):
        result = self._run(
            [
                ["ق-2", "2026-01-11", "غير متوازن", "1100", 5000, 0],
                ["ق-2", "2026-01-11", "غير متوازن", "3100", 0, 4000],
            ]
        )
        self.assertEqual(result["created"], 0, result)
        self.assertTrue(any("غير متوازن" in error["message"] for error in result["errors"]), result["errors"])
        self.assertFalse(JournalEntry.objects.exists())

    def test_unknown_account_is_refused(self):
        result = self._run(
            [
                ["ق-3", "2026-01-12", "حساب وهمي", "9999", 100, 0],
                ["ق-3", "2026-01-12", "حساب وهمي", "1100", 0, 100],
            ]
        )
        self.assertEqual(result["created"], 0, result)
        self.assertTrue(any("9999" in error["message"] for error in result["errors"]), result["errors"])

    def test_same_file_twice_does_not_duplicate(self):
        rows = [
            ["ق-4", "2026-01-13", "مصروف", "6000", 250, 0],
            ["ق-4", "2026-01-13", "مصروف", "1100", 0, 250],
        ]
        first = self._run(rows)
        second = self._run(rows)
        self.assertEqual(first["created"], 1, first)
        self.assertEqual(second["created"], 0, second)
        self.assertTrue(any("مستورد بالفعل" in error["message"] for error in second["errors"]), second["errors"])
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_two_entries_in_one_file(self):
        result = self._run(
            [
                ["ق-5", "2026-01-14", "أول", "1100", 100, 0],
                ["ق-5", "2026-01-14", "أول", "3100", 0, 100],
                ["ق-6", "2026-01-14", "تاني", "6000", 70, 0],
                ["ق-6", "2026-01-14", "تاني", "1100", 0, 70],
            ]
        )
        self.assertEqual(result["created"], 2, result)
        self.assertEqual(JournalEntry.objects.count(), 2)
        total = sum(entry.lines.count() for entry in JournalEntry.objects.all())
        self.assertEqual(total, 4)
