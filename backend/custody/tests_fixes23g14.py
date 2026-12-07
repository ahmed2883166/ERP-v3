"""عكس العهدة بتاريخ تنفيذ العكس لا تاريخ الصرف الأصلي.

صرف في يناير، إقفال يناير، عكس في مارس: حركة العكس وقيدها في مارس
(فترة مفتوحة) فيمر العكس، ويبقى تاريخ الصرف الأصلي مرجعًا في البيان.
"""

import datetime

from accounting.models import JournalEntry
from core.models import Period
from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase


class CustodyReversalDateTests(CustodyTestBase):
    def _close_january_2027(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(2027, 1, 1),
        ).update(is_closed=True)

    def test_reverse_issue_in_march_after_january_closed(self):
        data = self._issue(amount="5000", date="2027-01-05")
        self._close_january_2027()
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/reverse_issue/",
            {"reversal_date": "2027-03-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.issue_date, datetime.date(2027, 1, 5))
        self.assertEqual(custody.reversal_transaction.transaction_date, datetime.date(2027, 3, 10))
        self.assertEqual(custody.reversal_journal.entry_date, datetime.date(2027, 3, 10))
        self.assertIn("2027-01-05", custody.reversal_transaction.description)

    def test_reverse_issue_into_closed_period_refused(self):
        data = self._issue(amount="5000", date="2027-01-05")
        self._close_january_2027()
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/reverse_issue/",
            {"reversal_date": "2027-01-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
        self.assertIsNone(custody.reversal_transaction)

    def test_reverse_settlement_in_march_after_january_closed(self):
        data = self._issue(amount="5000", date="2027-01-05")
        settle = self._settle(data["id"], [self._line("6000", "2000")], returned="500", date="2027-01-20")
        self.assertEqual(settle.status_code, 201, settle.content)
        self._close_january_2027()
        resp = self.client.post(
            f"/api/custody/settlements/{settle.data['id']}/reverse/",
            {"reversal_date": "2027-03-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = CustodySettlement.objects.get(pk=settle.data["id"])
        self.assertEqual(settlement.settlement_date, datetime.date(2027, 1, 20))
        self.assertEqual(settlement.reversal_transaction.transaction_date, datetime.date(2027, 3, 10))
        self.assertIn("2027-01-20", settlement.reversal_transaction.description)
        reversal_journal = JournalEntry.objects.get(reversal_of=settlement.expense_journal)
        self.assertEqual(reversal_journal.entry_date, datetime.date(2027, 3, 10))
