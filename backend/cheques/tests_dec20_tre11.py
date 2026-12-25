"""TRE-11: شروط الشيك المؤجل المرحَّل لا تُعدَّل من الشاشة.

الشيك الوارد المؤجل يُرحَّل عند إنشائه (مدين أوراق قبض / دائن العميل)،
فتعديل مبلغه أو استحقاقه بعدها يفصل المستند عن قيده. التعديل المشروع
الباقي هو البيانات الوصفية (الملاحظات ونحوها)؛ وتصحيح مبلغ أو استحقاق
خاطئ يكون بإلغاء الشيك وعكس قيده ثم إعادة إنشائه، لا بتعديل صامت.
"""

import datetime
from decimal import Decimal

from .models import Cheque

from .tests import ChequeTests


class ChequeEditableBeforeClearanceTests(ChequeTests):
    def _patch(self, cheque, payload):
        return self.client.patch(f"/api/cheques/cheques/{cheque.pk}/", payload, format="json")

    def test_amount_and_due_date_edit_is_refused_after_posting(self):
        cheque = self._received(amount="1000", due_in_days=30, number="CH-EDIT")
        original_due = cheque.due_date
        new_due = original_due + datetime.timedelta(days=10)
        resp = self._patch(cheque, {"amount": "1200", "due_date": str(new_due)})
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("1000.00"))
        self.assertEqual(cheque.due_date, original_due)
        # البيانات الوصفية وحدها تبقى قابلة للتعديل قبل التحصيل.
        resp = self._patch(cheque, {"notes": "ملاحظة معدّلة"})
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.notes, "ملاحظة معدّلة")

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
