"""اختبارات بحث وفلترة قوائم الاستحقاقات والمصروفات المقدمة
(?search= / ?status= / ?date_from=&date_to= على record_date).

البحث: البيان + اسم/كود حساب المصروف.
الحالات — استحقاق: OPEN/PARTIALLY_PAID/PAID/REVERSED؛
مقدم: ACTIVE/COMPLETED/REVERSED.
"""

from accruals.tests import AccrualsTestBase


class AccrualSearchTests(AccrualsTestBase):
    def setUp(self):
        super().setUp()
        self.a1 = self._record_accrual(amount="12000", date="2027-01-10")  # «إيجار يناير»
        # استحقاق مارس: تاريخ استحقاقه بعد تاريخ تسجيله (AC-04).
        self.a2 = self._record_accrual(amount="5000", date="2027-03-05", due="2027-03-31")
        # تغيير بيان الثاني عبر ORM لتمييز البحث (الـ helper يثبّت البيان).
        from accruals.models import Accrual

        Accrual.objects.filter(pk=self.a2["id"]).update(description="صيانة معدات")
        self.a2["description"] = "صيانة معدات"
        # دفع جزئي للأول → PARTIALLY_PAID.
        resp = self._pay(self.a1["id"], "4000")
        self.assertEqual(resp.status_code, 201, resp.content)

    def _list(self, query=""):
        return self.client.get(f"/api/accruals/accruals/?company={self.company.id}{query}")

    def test_search_by_description_finds(self):
        resp = self._list("&search=إيجار")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])

    def test_search_by_expense_account_name_finds(self):
        resp = self._list("&search=مصروفات")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 2)

    def test_search_miss_returns_empty(self):
        resp = self._list("&search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("&status=PARTIALLY_PAID")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])
        resp = self._list("&status=OPEN")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])

    def test_date_range_on_record_date(self):
        resp = self._list("&date_from=2027-02-01")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])
        resp = self._list("&date_from=2027-01-01&date_to=2027-01-31")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])

    def test_combined_search_and_status(self):
        resp = self._list("&search=صيانة&status=OPEN")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])
        resp = self._list("&search=إيجار&status=OPEN")
        self.assertEqual(resp.data["results"], [])


class PrepaymentSearchTests(AccrualsTestBase):
    def setUp(self):
        super().setUp()
        self.p1 = self._record_prepayment(total="12000", months=12, date="2027-01-01")  # «إيجار سنة»
        self.p2 = self._record_prepayment(total="6000", months=6, start="2027-04-01", date="2027-04-01")
        from accruals.models import Prepayment

        Prepayment.objects.filter(pk=self.p2["id"]).update(description="تأمين سنة")
        self.p2["description"] = "تأمين سنة"
        # عكس الثاني → REVERSED (بلا أقساط).
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.p2['id']}/reverse/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def _list(self, query=""):
        return self.client.get(f"/api/accruals/prepayments/?company={self.company.id}{query}")

    def test_search_by_description_finds(self):
        resp = self._list("&search=تأمين")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p2["id"]])

    def test_search_miss_returns_empty(self):
        resp = self._list("&search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("&status=ACTIVE")
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p1["id"]])
        resp = self._list("&status=REVERSED")
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p2["id"]])

    def test_date_range_on_record_date(self):
        resp = self._list("&date_from=2027-03-01")
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p2["id"]])
        resp = self._list("&date_from=2027-01-01&date_to=2027-01-31")
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p1["id"]])

    def test_combined_search_and_date(self):
        resp = self._list("&search=إيجار&date_from=2027-01-01&date_to=2027-01-31")
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.p1["id"]])
        resp = self._list("&search=إيجار&date_from=2027-02-01")
        self.assertEqual(resp.data["results"], [])
