"""اختبارات بحث وفلترة قائمة العهد (?search= / ?status= / ?date_from=&date_to=).

البحث: الغرض + اسم/كود الموظف. الحالة: OPEN/PARTIALLY_SETTLED/CLOSED.
التاريخ: issue_date.
"""

from custody.tests import CustodyTestBase


class CustodySearchTests(CustodyTestBase):
    def setUp(self):
        super().setUp()
        self.c1 = self._issue(employee=self.emp, date="2027-01-05")
        self.c2 = self._issue(employee=self.emp2, date="2027-02-10")
        # تسوية جزئية للعهدة الأولى → PARTIALLY_SETTLED.
        resp = self._settle(self.c1["id"], [self._line("6000", "1000")])
        self.assertEqual(resp.status_code, 201, resp.content)

    def _list(self, query=""):
        return self.client.get(f"/api/custody/custodies/?company={self.company.id}{query}")

    def test_search_by_employee_name_finds(self):
        resp = self._list("&search=E001")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c1["id"]])

    def test_search_by_purpose_finds_both(self):
        resp = self._list("&search=مشتريات")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 2)

    def test_search_miss_returns_empty(self):
        resp = self._list("&search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("&status=PARTIALLY_SETTLED")
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c1["id"]])
        resp = self._list("&status=OPEN")
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c2["id"]])
        resp = self._list("&status=CLOSED")
        self.assertEqual(resp.data["results"], [])

    def test_date_range_on_issue_date(self):
        resp = self._list("&date_from=2027-02-01")
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c2["id"]])
        resp = self._list("&date_from=2027-01-01&date_to=2027-01-31")
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c1["id"]])

    def test_combined_search_and_status(self):
        resp = self._list("&search=E002&status=OPEN")
        self.assertEqual([c["id"] for c in resp.data["results"]], [self.c2["id"]])
        resp = self._list("&search=E001&status=OPEN")
        self.assertEqual(resp.data["results"], [])
