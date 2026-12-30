"""بند ١٠ (مسح الموديولات): البوليصة تحتفظ بربط قيود العكس بعد عكس التسليم.

كان `reverse_waybill_delivery` يعكس `owner_journal` و`unbilled_revenue_journal`
ثم يصفّرهما، فتفقد البوليصة أي إشارة للقيود المعكوسة — بخلاف مسار الفاتورة
الذي يحفظ قيد عكسه في حقل خاص. الحقلان الجديدان يحفظان قيد العكس نفسه.
"""

from logistics.models import Waybill

from .tests import LogisticsBase


class WaybillReversalJournalLinkTests(LogisticsBase):
    def _reverse(self, waybill_id):
        return self.client.post(
            f"/api/logistics/waybills/{waybill_id}/reverse-delivery/",
            {"reason": "تسليم مسجَّل بالخطأ — إعادة تسجيل"},
            format="json",
        )

    def test_reversal_journals_stay_linked_to_the_waybill(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        before = Waybill.objects.get(pk=wb["id"])
        owner_entry = before.owner_journal
        revenue_entry = before.unbilled_revenue_journal
        self.assertIsNotNone(owner_entry)
        self.assertIsNotNone(revenue_entry)

        self.assertEqual(self._reverse(wb["id"]).status_code, 200)

        row = Waybill.objects.get(pk=wb["id"])
        # الأصل يُفرَّغ كما كان، والعكس يُحفظ بدل أن يضيع.
        self.assertIsNone(row.owner_journal_id)
        self.assertIsNone(row.unbilled_revenue_journal_id)
        self.assertIsNotNone(row.owner_reversal_journal_id)
        self.assertIsNotNone(row.delivery_reversal_journal_id)
        self.assertEqual(row.owner_reversal_journal.reversal_of_id, owner_entry.pk)
        self.assertEqual(row.delivery_reversal_journal.reversal_of_id, revenue_entry.pk)
