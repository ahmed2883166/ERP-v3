"""عكس العهدة بتاريخ تنفيذ العكس لا تاريخ الصرف الأصلي.

صرف في شهر، إقفال ذلك الشهر، عكس في شهر لاحق: حركة العكس وقيدها في تاريخ
العكس (فترة مفتوحة) فيمر العكس، ويبقى تاريخ الصرف الأصلي مرجعًا في البيان.

التواريخ نسبية لنهار اليوم (‏clock.today، ويُثبَّت في الاختبارات بـ
TEST_TODAY): تاريخ ثابت في المستقبل يرفضه حارس تواريخ المستندات المالية
فيسقط الاختبار بلا علاقة بما يثبته.
"""

import datetime

from accounting.models import JournalEntry
from core.clock import today as clock_today
from core.models import Period
from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase

# الصرف قبل ٣٤٠ يومًا، التسوية بعده بعشرة أيام، والعكس بعدها بشهر — كلها في الماضي.
ISSUE_DATE = clock_today() - datetime.timedelta(days=340)
SETTLE_DATE = clock_today() - datetime.timedelta(days=330)
REVERSE_DATE = clock_today() - datetime.timedelta(days=300)
# تاريخ داخل نفس شهر الصرف: العكس فيه يجب أن يُرفض لأن فترته مقفولة.
INSIDE_ISSUE_MONTH = ISSUE_DATE.replace(day=25)


class CustodyReversalDateTests(CustodyTestBase):
    def _close_issue_period(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=ISSUE_DATE,
            end_date__gte=ISSUE_DATE,
        ).update(is_closed=True)

    def test_reverse_issue_after_issue_period_closed(self):
        data = self._issue(amount="5000", date=str(ISSUE_DATE))
        self._close_issue_period()
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/reverse_issue/",
            {"reversal_date": str(REVERSE_DATE)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.issue_date, ISSUE_DATE)
        self.assertEqual(custody.reversal_transaction.transaction_date, REVERSE_DATE)
        self.assertEqual(custody.reversal_journal.entry_date, REVERSE_DATE)
        self.assertIn(ISSUE_DATE.strftime("%d/%m/%Y"), custody.reversal_transaction.description)

    def test_reverse_issue_into_closed_period_refused(self):
        data = self._issue(amount="5000", date=str(ISSUE_DATE))
        self._close_issue_period()
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/reverse_issue/",
            {"reversal_date": str(INSIDE_ISSUE_MONTH)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
        self.assertIsNone(custody.reversal_transaction)

    def test_reverse_settlement_after_issue_period_closed(self):
        data = self._issue(amount="5000", date=str(ISSUE_DATE))
        settle = self._settle(data["id"], [self._line("6000", "2000")], returned="500", date=str(SETTLE_DATE))
        self.assertEqual(settle.status_code, 201, settle.content)
        self._close_issue_period()
        resp = self.client.post(
            f"/api/custody/settlements/{settle.data['id']}/reverse/",
            {"reversal_date": str(REVERSE_DATE)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = CustodySettlement.objects.get(pk=settle.data["id"])
        self.assertEqual(settlement.settlement_date, SETTLE_DATE)
        self.assertEqual(settlement.reversal_transaction.transaction_date, REVERSE_DATE)
        self.assertIn(SETTLE_DATE.strftime("%d/%m/%Y"), settlement.reversal_transaction.description)
        reversal_journal = JournalEntry.objects.get(reversal_of=settlement.expense_journal)
        self.assertEqual(reversal_journal.entry_date, REVERSE_DATE)
