"""مفتاح تداخل سعر الخط يشمل الفرع والنوع (M-070 — جزء المفتاح).

قبل الإصلاح: سعر لفرع آخر على نفس الخط كان يُرفض كتداخل، مع أن كل فرع
يسعّر خطه وlookup_route_price يختار بفرع البوليصة.
"""

import datetime

from core.models import Branch

from .tests import LogisticsBase


class RoutePriceOverlapKeyTests(LogisticsBase):
    def _post(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "shipper": self.shipper.pk,
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "vehicle_type": "تريلا",
            "price": "10000",
            "effective_from": str(self.today - datetime.timedelta(days=10)),
        }
        payload.update(overrides)
        return self.client.post("/api/logistics/route-prices/", payload, format="json")

    def test_same_branch_same_route_overlap_is_refused(self):
        self.assertEqual(self._post().status_code, 201)
        second = self._post(price="11000")
        self.assertEqual(second.status_code, 400, second.content)

    def test_other_branch_same_route_is_not_an_overlap(self):
        self.assertEqual(self._post().status_code, 201)
        other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        resp = self._post(branch=other.pk, price="9000")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_different_vehicle_type_is_not_an_overlap(self):
        self.assertEqual(self._post().status_code, 201)
        resp = self._post(vehicle_type="دينا", price="5000")
        self.assertEqual(resp.status_code, 201, resp.content)
