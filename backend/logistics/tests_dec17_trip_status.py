"""حالة الرحلة مسار أمامي: رحلة مكتملة لا تعود «جارية» بتعديل عادي.

COMPLETED حالة نهائية — الرجوع منها إلى IN_PROGRESS يفتح الرحلة من جديد
على إيراد ومصروفات قُرئت وصُرفت، فتُحسب مرتين في تقارير الربحية. التصحيح
يكون بعكس مصروفاتها أو بإلغائها صراحةً، لا بتعديل الحالة للخلف.
"""

from .tests import LogisticsBase


class TripStatusRegressionTests(LogisticsBase):
    def _trip(self):
        resp = self.client.post(
            "/api/logistics/trips/",
            {
                "branch": self.branch.pk,
                "vehicle": self.vehicle["id"],
                "driver": self.driver["id"],
                "origin": "طنطا",
                "destination": "القاهرة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_completed_trip_cannot_go_back_to_in_progress(self):
        trip_id = self._trip()
        resp = self.client.patch(f"/api/logistics/trips/{trip_id}/", {"status": "IN_PROGRESS"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.patch(f"/api/logistics/trips/{trip_id}/", {"status": "COMPLETED"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.patch(f"/api/logistics/trips/{trip_id}/", {"status": "IN_PROGRESS"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مكتملة", str(resp.data))
