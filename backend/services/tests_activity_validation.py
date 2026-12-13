"""تحقق الأرقام المالية في موديول الخدمات — السالب يُرفض وقت الحفظ برد 400.

القاعدة: أي رقم سالب، أو نسبة خارج مداها، يُرفض في الـ API برسالة عربية
واضحة تحمل اسم الحقل. لا يُترك لقيد قاعدة البيانات (CheckConstraint)
فيتحول IntegrityError إلى رد 500 بلا رسالة مفهومة.
"""

from .tests import ServicesBase

CONTRACTS = "/api/services/contracts/"
ORDERS = "/api/services/orders/"
MATERIALS = "/api/services/materials/"


class ContractMoneyValidationTests(ServicesBase):
    def _payload(self, **extra):
        data = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "title": "عقد تحقق",
            "billing_mode": "ONE_OFF",
            "price": "1000",
        }
        data.update(extra)
        return data

    def test_negative_price_is_rejected_with_400(self):
        resp = self.client.post(CONTRACTS, self._payload(price="-100"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("price", resp.json())

    def test_negative_total_amount_alias_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(price="0", total_amount="-50"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_negative_hourly_rate_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(hourly_rate="-1"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("hourly_rate", resp.json())

    def test_tax_rate_above_100_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(tax_rate="101"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.json())

    def test_negative_tax_rate_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(tax_rate="-5"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.json())

    def test_billing_day_out_of_range_is_rejected(self):
        for day in ("0", "29"):
            resp = self.client.post(CONTRACTS, self._payload(billing_day=day), format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("billing_day", resp.json())

    def test_patch_to_negative_price_is_rejected(self):
        contract = self.make_contract()
        resp = self.client.patch(f"{CONTRACTS}{contract['id']}/", {"price": "-10"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("price", resp.json())

    def test_zero_price_contract_is_accepted(self):
        # الصفر مسموح (عقد مجاني/داخلي) — المرفوض هو السالب وحده.
        resp = self.client.post(CONTRACTS, self._payload(price="0"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class OrderMoneyValidationTests(ServicesBase):
    def _payload(self, **extra):
        data = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "title": "أمر تحقق",
            "scheduled_date": str(self.today),
            "amount": "100",
        }
        data.update(extra)
        return data

    def test_negative_order_amount_is_rejected(self):
        resp = self.client.post(ORDERS, self._payload(amount="-10"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.json())

    def test_negative_hourly_rate_is_rejected(self):
        resp = self.client.post(ORDERS, self._payload(hourly_rate="-5"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("hourly_rate", resp.json())

    def test_order_tax_rate_above_100_is_rejected(self):
        resp = self.client.post(ORDERS, self._payload(tax_rate="150"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.json())

    def test_negative_actual_hours_is_rejected(self):
        resp = self.client.post(ORDERS, self._payload(actual_hours="-2"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("actual_hours", resp.json())


class MaterialMoneyValidationTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.order = self.make_order()
        self.product = self.make_product("VAL-1")

    def _payload(self, **extra):
        data = {
            "order": self.order["id"],
            "product": self.product.pk,
            "warehouse": self.warehouse.pk,
            "quantity": "1",
        }
        data.update(extra)
        return data

    def test_negative_material_unit_price_is_rejected(self):
        resp = self.client.post(MATERIALS, self._payload(unit_price="-3"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("unit_price", resp.json())

    def test_zero_material_quantity_is_rejected(self):
        resp = self.client.post(MATERIALS, self._payload(quantity="0"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("quantity", resp.json())

    def test_material_tax_rate_above_100_is_rejected(self):
        resp = self.client.post(MATERIALS, self._payload(tax_rate="200"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.json())
