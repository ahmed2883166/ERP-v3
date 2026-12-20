"""TRE-11 (منخفض): تعديل المبلغ والاستحقاق والطرف قبل التحصيل.

كان المسلسل يسمح باسم البنك والتوزيع والملاحظات فقط، فشيك بمبلغ خطأ
يُلغى ويُعاد إنشاؤه. الآن يُعدَّل قبل التحصيل بصلاحية التعديل، مع سطر
تدقيق بالقديم والجديد وفحص التوزيع والنوع.
"""

import datetime
from decimal import Decimal

from audit.models import AuditLog

from .models import Cheque

from .tests import ChequeTests


class ChequeEditableBeforeClearanceTests(ChequeTests):
    def _patch(self, cheque, payload):
        return self.client.patch(f"/api/cheques/cheques/{cheque.pk}/", payload, format="json")

    def test_amount_and_due_date_can_be_edited_before_collection(self):
        cheque = self._received(amount="1000", due_in_days=30, number="CH-EDIT")
        new_due = cheque.due_date + datetime.timedelta(days=10)
        resp = self._patch(cheque, {"amount": "1200", "due_date": str(new_due)})
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("1200.00"))
        self.assertEqual(cheque.due_date, new_due)
        log = AuditLog.objects.filter(resource_type="cheque", object_id=str(cheque.pk)).order_by("-id").first()
        self.assertIsNotNone(log)
        self.assertIn("amount", str(log.details))

    def test_amount_edit_is_refused_after_collection(self):
        cheque = self._received(amount="1000", number="CH-CLEARED")
        cheque.status = Cheque.Status.CLEARED
        cheque.save(update_fields=["status"])
        resp = self._patch(cheque, {"amount": "1200"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_due_date_before_issue_is_refused(self):
        cheque = self._received(number="CH-DUE")
        resp = self._patch(cheque, {"due_date": str(cheque.issue_date - datetime.timedelta(days=1))})
        self.assertEqual(resp.status_code, 400, resp.content)
