"""TRE-8: عكس تسوية عهدة بعد صرف عهدة جديدة لنفس الموظف.

كان العكس يمرّ: يُعكس قيد المصروفات والمرتجع، ثم تُعاد حالة العهدة إلى
OPEN/PARTIALLY_SETTLED — فيصطدم الموظف بقيد التفرد
`uq_custody_one_open_per_employee` (عهدة مفتوحة واحدة لكل موظف)، وينفجر
الطلب بخطأ قاعدة بيانات بعد أن رُحّل القيد العكسي.

القرار: يُرفض العكس برسالة قبل أي أثر، مثل قرار صندوق النثريات (عكس
التجديد أولًا). العهدة الأخرى تُقفل أو يُعكس صرفها، ثم يُعاد العكس.
"""

from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase


class ReopenWithAnotherOpenCustodyTests(CustodyTestBase):
    def _closed_custody_and_settlement(self):
        first = self._issue(amount="5000", date="2027-01-05")
        settled = self._settle(first["id"], [self._line("6100", "5000", "إيصال ١")], date="2027-01-10")
        self.assertEqual(settled.status_code, 201, settled.content)
        self.assertEqual(Custody.objects.get(pk=first["id"]).status, Custody.Status.CLOSED)
        return first, settled.data["id"]

    def test_reverse_settlement_refused_when_employee_has_new_open_custody(self):
        first, settlement_id = self._closed_custody_and_settlement()
        second = self._issue(amount="3000", date="2027-01-15")
        self.assertEqual(second["status"], "OPEN")

        resp = self.client.post(f"/api/custody/settlements/{settlement_id}/reverse/", {}, format="json")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عهدة مفتوحة", str(resp.data))
        # لا أثر: التسوية ما زالت مرحّلة والعهدتان على حالهما.
        self.assertEqual(CustodySettlement.objects.get(pk=settlement_id).status, CustodySettlement.Status.POSTED)
        self.assertEqual(Custody.objects.get(pk=first["id"]).status, Custody.Status.CLOSED)
        self.assertEqual(Custody.objects.get(pk=second["id"]).status, Custody.Status.OPEN)

    def test_reverse_settlement_allowed_after_second_custody_is_reversed(self):
        first, settlement_id = self._closed_custody_and_settlement()
        second = self._issue(amount="3000", date="2027-01-15")
        reversed_issue = self.client.post(
            f"/api/custody/custodies/{second['id']}/reverse_issue/",
            {"reversal_date": "2027-01-16"},
            format="json",
        )
        self.assertEqual(reversed_issue.status_code, 200, reversed_issue.content)

        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/",
            {"reversal_date": "2027-01-21"},
            format="json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(CustodySettlement.objects.get(pk=settlement_id).status, CustodySettlement.Status.REVERSED)
        self.assertEqual(Custody.objects.get(pk=first["id"]).status, Custody.Status.OPEN)
