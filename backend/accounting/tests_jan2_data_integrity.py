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
from partners.models import Customer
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
        result = report["checks"][0]

        self.assertTrue(
            any("بلا طرف" in warning for warning in report["warnings"]),
            report["warnings"],
        )
        # الصف الوحيد اللي بيطلب مراجعة هو «غير منسوب» — مفيش فرق منسوب لطرف.
        review = [row for row in result["rows"] if row["needs_review"]]
        self.assertEqual([row["partner_name"] for row in review], ["غير منسوب"])
        self.assertEqual(review[0]["gl_balance"], "250.00")
        self.assertFalse(report["ok"])

    def test_real_difference_on_a_tagged_line_is_still_reported(self):
        """سطر منسوب لطرف بلا مستند في كشفه = فرق حقيقي لازم يظهر."""
        customer = Customer.objects.create(company=self.company, name="عميل بفرق")
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number="JE-TAGGED",
            entry_date=datetime.date(2026, 12, 21),
            status=JournalEntry.Status.POSTED,
        )
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "1100"),
            debit=700,
            credit=0,
            description="سطر منسوب للعميل",
            customer=customer,
        )

        result = data_integrity.check_customer_balance(self.company)
        row = next(row for row in result["rows"] if row["partner_id"] == customer.pk)

        self.assertEqual(row["statement_balance"], "0.00")
        self.assertEqual(row["gl_balance"], "700.00")
        self.assertEqual(row["difference"], "-700.00")
        self.assertTrue(row["needs_review"])
        self.assertFalse(result["ok"])
