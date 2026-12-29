"""٢٨/١٢ — الفاتورة المعكوسة تفضل في قائمة الفواتير بحالة «معكوسة».

شكوى أحمد: فاتورة بيع اتعملت وعُكست، فاختفت من قائمة الفواتير. التست
يثبّت السلوك الصحيح على مستوى الـAPI نفسه: العكس لا يحذف ولا يخفي —
الحالة تتحول إلى REVERSED، والسطر يفضل في القائمة (بلا فلتر)، وفلتر
الحالة يرجّعه أو يستبعده بصراحة، ورقم مستند العكس بيوصل مع السطر.
"""

from accounting.models import JournalEntry
from retail.models import SalesInvoice
from retail.tests_bundle_b import BundleBBase


class ReversedInvoiceStaysInListTests(BundleBBase):
    def _list(self, status=None):
        url = f"/api/retail/invoices/?company={self.company.pk}&customer={self.customer.pk}"
        if status:
            url += f"&status={status}"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data.get("results", []) if isinstance(resp.data, dict) else resp.data
        return {row["id"]: row for row in rows}

    def _reverse(self, invoice_id):
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/",
            {"reason": "فاتورة خاطئة — اختبار القائمة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        return invoice

    def test_reversed_invoice_is_still_listed(self):
        posted = self._post_invoice(qty="2")
        self._reverse(posted["id"])
        rows = self._list()
        self.assertIn(posted["id"], rows, "الفاتورة المعكوسة اختفت من القائمة بلا فلتر")
        self.assertEqual(rows[posted["id"]]["status"], "REVERSED")

    def test_status_filter_returns_or_excludes_it_explicitly(self):
        posted = self._post_invoice(qty="2")
        self._reverse(posted["id"])
        self.assertIn(posted["id"], self._list(status="REVERSED"))
        self.assertNotIn(posted["id"], self._list(status="POSTED"))

    def test_row_carries_the_reversal_entry_number(self):
        posted = self._post_invoice(qty="2")
        invoice = self._reverse(posted["id"])
        row = self._list()[posted["id"]]
        # رقم مستند العكس: قيد واحد عكسي مرتبط بقيد الفاتورة.
        self.assertTrue(row.get("reversal_entry_number"), row)
        reversal = JournalEntry.objects.filter(reversal_of=invoice.journal_entry).first()
        self.assertIsNotNone(reversal, "مفيش قيد عكسي مرتبط بقيد الفاتورة")
        self.assertEqual(row["reversal_entry_number"], reversal.number)
