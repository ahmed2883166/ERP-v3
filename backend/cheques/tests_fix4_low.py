"""دفعة 4 — شيكات 8/9/11 وجديد5."""

import datetime

from accounting.closing import pre_close_notices
from accounting.models import JournalEntry
from core.services import create_fiscal_year

from .models import Cheque
from .serializers import ChequeSerializer
from .services import cancel_cheque, deposit_cheque, revert_cheque_action
from .tests import ChequeTests


class Fix4ChequeLowTests(ChequeTests):
    def _enable_post_dated(self):
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])

    def test_partial_collection_announced_in_api(self):
        cheque = self._received(number="CH-F4-PART")
        # بند ٤٩: التحصيل الجزئي صار مدعومًا — الإعلان في الـAPI يتبعه.
        self.assertTrue(ChequeSerializer(cheque).data["partial_collection_supported"])

    def test_notices_include_bounced_and_deposited_due_next_year(self):
        year = create_fiscal_year(self.company, self.today.year)
        bounced = self._received(number="CH-F4-BOUNCED", due_in_days=5)
        Cheque.objects.filter(pk=bounced.pk).update(status=Cheque.Status.BOUNCED, bounced_date=self.today)
        deposited = self._received(number="CH-F4-DEP", due_in_days=400)
        Cheque.objects.filter(pk=deposited.pk).update(status=Cheque.Status.UNDER_COLLECTION, deposit_date=self.today)
        notices = pre_close_notices(self.company, year)
        row = next(n for n in notices if n["kind"] == "cheques_open")
        labels = " ".join(item["label"] for item in row["items"])
        self.assertIn("CH-F4-BOUNCED", labels)
        self.assertIn("CH-F4-DEP", labels)
        self.assertEqual(row["count"], 2)

    def test_edit_cheque_number_and_under_collection(self):
        cheque = self._received(number="CH-F4-OLD")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        res = self.client.patch(
            f"/api/cheques/cheques/{cheque.pk}/?company={self.company.pk}",
            {"cheque_number": "CH-F4-NEW"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.cheque_number, "CH-F4-NEW")
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)

    def test_revert_cancel_received_post_dated_restores_receipt_entry(self):
        self._enable_post_dated()
        cheque = self._received(number="CH-F4-REC-PD", due_in_days=30)
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        cancel_cheque(cheque, user=self.user, reason="إلغاء بالخطأ")
        cheque.refresh_from_db()
        self.assertEqual(
            JournalEntry.objects.get(pk=cheque.post_dated_receipt_entry_id).status,
            JournalEntry.Status.REVERSED,
        )
        # الاستحقاق مرّ قبل عكس الإلغاء.
        Cheque.objects.filter(pk=cheque.pk).update(due_date=self.today - datetime.timedelta(days=1))
        cheque.refresh_from_db()
        revert_cheque_action(cheque, user=self.user, reason="رجوع عن الإلغاء")
        cheque.refresh_from_db()
        entry = JournalEntry.objects.get(pk=cheque.post_dated_receipt_entry_id)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_revert_cancel_issued_post_dated_after_due_restores_issue(self):
        self._enable_post_dated()
        cheque = self._issued(number="CH-F4-ISS-PD", due_in_days=30)
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        cancel_cheque(cheque, user=self.user, reason="إلغاء بالخطأ")
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        Cheque.objects.filter(pk=cheque.pk).update(due_date=self.today - datetime.timedelta(days=1))
        cheque.refresh_from_db()
        revert_cheque_action(cheque, user=self.user, reason="رجوع عن الإلغاء")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        self.assertIsNotNone(cheque.post_dated_interim_entry_id)
