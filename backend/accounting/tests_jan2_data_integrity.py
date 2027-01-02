"""أداة فحص سلامة البيانات (check_data_integrity): أخطاء ظهرت على قاعدة حقيقية.

1. فحص «مستندات بلا قيد» كان يسقط بـAttributeError على أسماء الحقول النصية،
   فيطلع «تعذّر الفحص» بدل تقرير.
2. تحذيرات الفحص (مثل «سطور على حساب المراقبة بلا طرف») كانت تُحفظ في نتيجة
   الفحص ولا تُجمع في تقرير الشركة، فتظهر فروق بلا تفسير.
"""

import datetime

from django.test import TestCase

from accounting import data_integrity
from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from purchasing.tests import make_company
from retail.models import SalesInvoice


class DataIntegrityDocumentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_documents_check_reports_missing_entry_instead_of_crashing(self):
        """فاتورة مرحّلة بلا قيد تظهر كصف مراجعة، والفحص ما يسقطش."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            invoice_date=datetime.date(2026, 12, 20),
            customer=None,
            status=SalesInvoice.Status.POSTED,
        )
        result = data_integrity.check_documents(self.company)

        self.assertNotIn("error", result)
        numbers = {row["number"] for row in result["rows"]}
        self.assertIn(getattr(invoice, "number", "") or f"#{invoice.pk}", numbers)
        self.assertTrue(all(row["needs_review"] for row in result["rows"]))


class DataIntegrityWarningsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_check_warnings_reach_the_company_report(self):
        """سطور على حساب العملاء بلا طرف: التحذير يوصل لتقرير الشركة."""
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JE-UNTAGGED",
            entry_date=datetime.date(2026, 12, 20),
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "1100"),
            debit=250,
            credit=0,
            description="سطر بلا طرف",
        )

        report = data_integrity.run_checks(self.company, checks=["customer_balance"])

        self.assertTrue(
            any("بلا طرف" in warning for warning in report["warnings"]),
            report["warnings"],
        )
        self.assertFalse(report["ok"])
