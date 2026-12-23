"""عرض القيد من شاشة القيود: تفاصيل كاملة، وربط عكسي من المستند إلى قيده.

الشاشة كانت تعرض صفوف العمليات ولا تفتح منها شيئًا؛ هنا يُختبر ما يحتاجه
فتح القيد: تفاصيل القيد بسطوره وإجماليه ومصدره، والقيود الخاصة بمستند
واحد (‏/documents/<النوع>/<المعرّف>).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.journal_sources import (
    DOCUMENT_SOURCES,
    source_types_for_document,
)
from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.tests import make_company
from partners.services import create_customer_with_opening
from retail.models import SalesInvoice


class JournalEntryDetailTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        accounts = list(ChartOfAccount.objects.filter(company=self.company)[:2])
        self.assertTrue(len(accounts) >= 2, "شجرة الحسابات الافتراضية بلا حسابين")
        self.debit_account, self.credit_account = accounts[0], accounts[1]
        self.entry = JournalEntry.objects.create(
            company=self.company,
            entry_date=self.today,
            number="JE-0001",
            status=JournalEntry.Status.POSTED,
            description="بيع فاتورة",
            source_type="sales_invoice",
            source_id="500",
        )
        JournalLine.objects.create(entry=self.entry, account=self.debit_account, debit=Decimal("1000.00"))
        JournalLine.objects.create(entry=self.entry, account=self.credit_account, credit=Decimal("1000.00"))
        self.other = JournalEntry.objects.create(
            company=self.company,
            entry_date=self.today,
            number="JE-0002",
            status=JournalEntry.Status.POSTED,
            description="قيد يدوي",
        )

    def _detail(self, pk):
        response = self.client.get(f"/api/accounting/journals/{pk}/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.data

    def _for_document(self, doc_type, doc_id):
        response = self.client.get(
            f"/api/accounting/journals/for-document/?doc_type={doc_type}&doc_id={doc_id}&company={self.company.pk}"
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.data

    # --- تفاصيل القيد ------------------------------------------------------

    def test_detail_has_lines_with_account_code_and_name(self):
        row = self._detail(self.entry.pk)
        self.assertEqual(len(row["lines"]), 2)
        codes = {line["account_code"] for line in row["lines"]}
        self.assertEqual(codes, {self.debit_account.code, self.credit_account.code})
        self.assertTrue(all(line["account_name"] for line in row["lines"]))

    def test_detail_has_balanced_totals(self):
        row = self._detail(self.entry.pk)
        self.assertEqual(Decimal(row["total_debit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["total_credit"]), Decimal("1000.00"))

    def test_detail_carries_source_label_and_document_type(self):
        row = self._detail(self.entry.pk)
        self.assertEqual(row["source_label"], "فاتورة بيع")
        self.assertEqual(row["source_document_type"], "sales_invoice")
        self.assertEqual(row["source_type"], "sales_invoice")
        self.assertEqual(row["source_id"], "500")

    def test_manual_entry_has_no_document(self):
        row = self._detail(self.other.pk)
        self.assertEqual(row["source_label"], "قيد يدوي")
        self.assertEqual(row["source_document_type"], "")
        self.assertEqual(row["source_number"], "")

    def test_partner_name_comes_from_the_source_document(self):
        """الطرف يُقرأ من مستند القيد: سطر القيد نفسه بلا طرف."""
        branch = self.company.branches.filter(is_main=True).first()
        customer = create_customer_with_opening(company=self.company, name="عميل كشف الطرف", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=customer,
            number="INV-90001",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.DRAFT,
            total=Decimal("100"),
        )
        entry = JournalEntry.objects.create(
            company=self.company,
            entry_date=self.today,
            number="JE-9001",
            status=JournalEntry.Status.POSTED,
            description="فاتورة بيع",
            source_type="sales_invoice",
            source_id=str(invoice.pk),
        )
        JournalLine.objects.create(entry=entry, account=self.debit_account, debit=Decimal("100.00"))
        JournalLine.objects.create(entry=entry, account=self.credit_account, credit=Decimal("100.00"))
        row = self._detail(entry.pk)
        self.assertEqual(row["partner_name"], "عميل كشف الطرف")

    def test_partner_name_is_null_for_manual_entry(self):
        row = self._detail(self.other.pk)
        self.assertIsNone(row["partner_name"])

    def test_partner_name_is_null_when_the_document_is_missing(self):
        # قيد يشير إلى فاتورة غير موجودة: لا اسم مخترع، ولا خطأ.
        row = self._detail(self.entry.pk)
        self.assertIsNone(row["partner_name"])

    def test_detail_is_scoped_to_the_company(self):
        other_company, other_user = make_company(username="admin-other-company")
        client = APIClient()
        client.force_authenticate(user=other_user)
        response = client.get(f"/api/accounting/journals/{self.entry.pk}/?company={other_company.pk}")
        self.assertIn(response.status_code, (403, 404), response.content)

    # --- الربط العكسي: المستند ← القيد -------------------------------------

    def test_for_document_returns_only_that_documents_entries(self):
        data = self._for_document("sales_invoice", "500")
        self.assertEqual([row["id"] for row in data["entries"]], [self.entry.pk])
        self.assertEqual(data["entries"][0]["number"], "JE-0001")
        self.assertEqual(data["entries"][0]["source_label"], "فاتورة بيع")
        self.assertEqual(data["source_types"], ["sales_invoice"])

    def test_for_document_ignores_other_document_ids(self):
        data = self._for_document("sales_invoice", "501")
        self.assertEqual(data["entries"], [])

    def test_for_document_unknown_document_type_returns_empty(self):
        data = self._for_document("not_a_document", "500")
        self.assertEqual(data["entries"], [])
        self.assertEqual(data["source_types"], [])

    def test_for_document_rejects_non_numeric_id(self):
        self.assertEqual(self._for_document("sales_invoice", "abc")["entries"], [])

    def test_for_document_maps_print_sheet_types_to_source_types(self):
        # نوع ورقة الطباعة قد يختلف عن نوع المصدر (عرض السعر quotation ←
        # sales_quotation)، والخريطة في الخادم وحدها.
        self.assertEqual(source_types_for_document("sales_quotation"), ["quotation"])
        self.assertEqual(source_types_for_document("cheque"), ["cheque"])
        for source_type, spec in DOCUMENT_SOURCES.items():
            self.assertEqual(source_types_for_document(spec.doc_type), [source_type])

    # --- فلتر source_id في القائمة -----------------------------------------

    def test_source_id_filter_narrows_the_list(self):
        response = self.client.get(f"/api/accounting/journals/?company={self.company.pk}&source_id=500")
        self.assertEqual(response.status_code, 200, response.content)
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        self.assertEqual([row["id"] for row in rows], [self.entry.pk])
