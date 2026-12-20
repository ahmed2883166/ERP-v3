"""بند ٢٢٨ — أعمار العهد (كانت غير موجودة).

العهدة نقد خرج من الخزينة وبقي أمانة في يد الموظف حتى التسوية، ولم يكن
في البرنامج تقرير يقول كم أمانة قائمة ولا منذ متى. الشريحة من تاريخ
الصرف حتى تاريخ التقرير، والمبلغ المتبقي غير المسوَّى وحده.
"""

import datetime
from decimal import Decimal

from custody.tests import CustodyTestBase


class CustodyAgingTests(CustodyTestBase):
    def _aging(self, as_of):
        resp = self.client.get(f"/api/custody/custodies/aging/?as_of={as_of}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _bucket(self, data, key):
        return next(b for b in data["buckets"] if b["key"] == key)

    def test_open_custody_ages_from_its_issue_date(self):
        self._issue(amount="5000", date="2027-01-05")
        data = self._aging("2027-02-20")
        self.assertEqual(Decimal(data["grand_total"]), Decimal("5000"))
        self.assertEqual(data["open_count"], 1)
        self.assertEqual(Decimal(self._bucket(data, "d31_60")["total"]), Decimal("5000"))
        self.assertEqual(self._bucket(data, "d31_60")["count"], 1)
        self.assertEqual(data["rows"][0]["days"], 46)

    def test_settled_custody_leaves_the_report(self):
        custody = self._issue(amount="5000", date="2027-01-05")
        self.assertEqual(self._settle(custody["id"], [self._line("6000", "5000")]).status_code, 201)
        data = self._aging("2027-02-20")
        self.assertEqual(Decimal(data["grand_total"]), Decimal("0"))
        self.assertEqual(data["open_count"], 0)

    def test_partially_settled_custody_shows_remaining_only(self):
        custody = self._issue(amount="5000", date="2027-01-05")
        self.assertEqual(self._settle(custody["id"], [self._line("6000", "2000")]).status_code, 201)
        data = self._aging("2027-02-20")
        self.assertEqual(Decimal(data["grand_total"]), Decimal("3000"))
        self.assertEqual(Decimal(self._bucket(data, "d31_60")["total"]), Decimal("3000"))

    def test_as_of_before_issue_date_excludes_the_custody(self):
        self._issue(amount="5000", date="2027-01-05")
        data = self._aging("2027-01-01")
        self.assertEqual(data["open_count"], 0)
        self.assertEqual(Decimal(data["grand_total"]), Decimal("0"))

    def test_old_custody_falls_in_the_last_bucket(self):
        self._issue(amount="1000", date="2027-01-05")
        data = self._aging("2027-09-30")
        self.assertEqual(Decimal(self._bucket(data, "d180_plus")["total"]), Decimal("1000"))

    def test_reversed_custody_leaves_the_report(self):
        custody = self._issue(amount="5000", date="2027-01-05")
        resp = self.client.post(
            f"/api/custody/custodies/{custody['id']}/reverse_issue/",
            {"reason": "صُرفت بالخطأ", "reversal_date": str(datetime.date(2027, 1, 10))},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = self._aging("2027-02-20")
        self.assertEqual(Decimal(data["grand_total"]), Decimal("0"))
