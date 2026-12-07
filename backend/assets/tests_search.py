"""اختبارات بحث وفلترة قائمة الأصول (?search= / ?status= / ?date_from=&date_to=).

البحث: الكود + الاسم + الرقم التسلسلي + العهدة + اسم الفئة.
الحالة: ACTIVE/DISPOSED. التاريخ: acquisition_date.
"""

from assets.models import Asset
from assets.tests import AssetsTestBase


class AssetSearchTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        self.a1 = self._create_asset(acquisition_date="2027-01-01")
        self.a2 = self._create_asset(acquisition_date="2027-06-15")
        # تمييز الثاني بالاسم والرقم التسلسلي والعهدة عبر ORM.
        Asset.objects.filter(pk=self.a2["id"]).update(
            name_ar="سيارة إسعاف", serial_number="SN-777", custodian="أحمد محمد"
        )
        # استبعاد الأول عبر ORM (الفلترة على الحالة هي المقصودة هنا،
        # لا تدفق الاستبعاد نفسه — مغطى في tests.py).
        Asset.objects.filter(pk=self.a1["id"]).update(status="DISPOSED")

    def _list(self, query=""):
        return self.client.get(f"/api/assets/assets/?company={self.company.id}{query}")

    def test_search_by_code_finds(self):
        resp = self._list("&search=AST-00001")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])

    def test_search_by_name_finds(self):
        resp = self._list("&search=إسعاف")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])

    def test_search_by_serial_number_finds(self):
        resp = self._list("&search=SN-777")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])

    def test_search_miss_returns_empty(self):
        resp = self._list("&search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("&status=ACTIVE")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])
        resp = self._list("&status=DISPOSED")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])

    def test_date_range_on_acquisition_date(self):
        resp = self._list("&date_from=2027-03-01")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])
        resp = self._list("&date_from=2027-01-01&date_to=2027-01-31")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a1["id"]])

    def test_combined_search_and_status(self):
        resp = self._list("&search=إسعاف&status=ACTIVE")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.a2["id"]])
        resp = self._list("&search=إسعاف&status=DISPOSED")
        self.assertEqual(resp.data["results"], [])
