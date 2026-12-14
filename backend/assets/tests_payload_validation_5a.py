"""أصول (الدفعة الأولى): إجراءات الأصل والنقل تُفحص كمسلسل قبل الخدمة.

كانت الـViews تقرأ `request.data` مباشرة: معرّف حساب خزينة نصي أو من شركة
أخرى يصل إلى الخدمة، ومبلغ اقتناء نصي أو سالب، وتاريخ استبعاد نصي، ومكوّن
من أصل آخر يُرفض برسالة خدمة، وحقول مجهولة تُسقَط بصمت.
"""

from assets.tests import AssetsTestBase


class AssetActionPayloadTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        self.asset_id = self._create_asset().data["id"]
        self._fund(self.cash)

    def _url(self, action):
        return f"/api/assets/assets/{self.asset_id}/{action}/?company={self.company.id}"

    def test_acquire_cash_requires_account(self):
        resp = self.client.post(self._url("acquire_cash"), {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("treasury_account", resp.data)

    def test_acquire_cash_rejects_unknown_field(self):
        resp = self.client.post(
            self._url("acquire_cash"), {"treasury_account": self.cash.id, "bogus": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_acquire_cash_accepts_valid_payload(self):
        resp = self.client.post(self._url("acquire_cash"), {"treasury_account": self.cash.id}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_impair_rejects_non_positive_amount(self):
        self._acquire_cash(self.asset_id)
        resp = self.client.post(self._url("impair"), {"amount": "0", "event_date": "2027-01-31"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_impair_rejects_unknown_field(self):
        self._acquire_cash(self.asset_id)
        resp = self.client.post(
            self._url("impair"),
            {"amount": "100", "event_date": "2027-01-31", "component": None, "bogus": "x"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_revalue_requires_new_book_value(self):
        self._acquire_cash(self.asset_id)
        resp = self.client.post(self._url("revalue"), {"event_date": "2027-01-31"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("new_book_value", resp.data)

    def test_dispose_requires_date(self):
        self._acquire_cash(self.asset_id)
        resp = self.client.post(self._url("dispose"), {"proceeds": "0"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("disposal_date", resp.data)

    def test_change_estimate_requires_reason(self):
        self._acquire_cash(self.asset_id)
        resp = self.client.post(
            self._url("change-estimate"),
            {"effective_date": "2027-02-01", "new_remaining_life_months": 24},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("reason", resp.data)

    def test_movement_requires_asset_and_date(self):
        resp = self.client.post(
            "/api/assets/movements/?company=%s" % self.company.id,
            {"to_location": "مخزن 2"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("asset", resp.data)
        self.assertIn("movement_date", resp.data)

    def test_movement_rejects_unknown_field(self):
        resp = self.client.post(
            "/api/assets/movements/?company=%s" % self.company.id,
            {"asset": self.asset_id, "movement_date": "2027-02-01", "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)
