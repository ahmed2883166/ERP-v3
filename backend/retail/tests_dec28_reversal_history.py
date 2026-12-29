"""٢٨/١٢ — سجل الفاتورة: سطر العكس فيه التاريخ والمستخدم ورقم قيد العكس.

السجل كان يعرض «عكس» وتاريخه ومن فعله، لكن **رقم قيد العكس** ما كانش
مسجَّلًا ولا معروضًا، فالمحاسب يدوّر على القيد بنفسه. التست يثبّت أن حدث
العكس يحمل رقم القيد في تفاصيله، وأن الحالة انتقلت من «مرحّلة» إلى
«معكوسة»، وأن المستخدم مذكور بالاسم لا بمعرّف.
"""

from accounting.models import JournalEntry
from retail.models import SalesInvoice
from retail.tests_bundle_b import BundleBBase


class ReversalHistoryTests(BundleBBase):
    def _reverse(self, invoice_id):
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/",
            {"reason": "فاتورة خاطئة — اختبار السجل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _history(self, invoice_id):
        resp = self.client.get(f"/api/retail/invoices/{invoice_id}/history/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_reverse_entry_carries_journal_number_and_user(self):
        posted = self._post_invoice(qty="2")
        invoice = self._reverse(posted["id"])
        entries = self._history(posted["id"])
        reverse_rows = [row for row in entries if row["action"] == "reverse"]
        self.assertEqual(len(reverse_rows), 1, entries)
        row = reverse_rows[0]
        reversal = JournalEntry.objects.filter(reversal_of=invoice.journal_entry).first()
        self.assertIsNotNone(reversal)
        self.assertEqual(row["details"]["journal_number"], reversal.number)
        self.assertTrue(row["user_name"] and row["user_name"] != "—")
        self.assertEqual(row["status"]["to"], "معكوسة")
        self.assertEqual(row["status"]["from"], "مرحّلة")
        self.assertTrue(row["verb_label"] or row["action_label"])

    def test_history_has_the_creation_entry_too(self):
        posted = self._post_invoice(qty="1")
        # الاختبار كان بيتوقع حدث «reverse» من غير ما يعكس أصلًا، فالسجل
        # مافيهوش غير «create» والـindex بيرمي ValueError. نعكس الأول.
        self._reverse(posted["id"])
        entries = self._history(posted["id"])
        self.assertTrue(any(row["action"] == "create" for row in entries), entries)
        # الأحدث أولًا: العكس قبل الإنشاء.
        actions = [row["action"] for row in entries]
        self.assertLess(actions.index("reverse"), actions.index("create"))
