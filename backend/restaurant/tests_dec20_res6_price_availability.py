"""RES-6 — سعر وتوفر البند من القائمة لا من العميل.

العيب: `unit_price` كان رقمًا حرًّا من العميل بلا مقارنة بسعر القائمة،
و`is_available` ما كانش يُقرأ في مسار الطلب خالص — فصنف سعره 1000 وغير
متاح يُباع بـ1.00 ويمرّ بلا اعتراض.

القاعدة: غير المتاح لا يُباع · السعر لا يزيد على سعر القائمة · النقص
مسموح بسبب مكتوب يُحفظ مع البند.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from restaurant.models import MenuItem
from restaurant.tests import make_company

ORDERS_URL = "/api/restaurant/orders/"


class LinePriceAndAvailabilityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.steak = MenuItem.objects.create(
            company=self.company, name="ستيك", price=Decimal("1000"), category="أكل"
        )

    def _post(self, unit_price, reason=None, item=None):
        line = {
            "menu_item": (item or self.steak).pk,
            "description": "ستيك",
            "quantity": "1",
            "unit_price": unit_price,
            "tax_rate": "14",
        }
        if reason is not None:
            line["price_override_reason"] = reason
        return self.client.post(
            ORDERS_URL,
            {"table_number": "T1", "lines": [line]},
            format="json",
        )

    def test_price_above_the_listed_price_is_refused(self):
        resp = self._post("1200")
        self.assertEqual(resp.status_code, 400, resp.content)
        body = str(resp.data)
        self.assertIn("ستيك", body)
        self.assertIn("1000", body)

    def test_price_below_the_listed_price_needs_a_reason(self):
        resp = self._post("1.00")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب", str(resp.data))

    def test_a_reasoned_discount_is_accepted_and_the_reason_is_saved(self):
        resp = self._post("1.00", reason="عرض افتتاح الفرع")
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        self.assertEqual(Decimal(line["unit_price"]), Decimal("1.00"))
        self.assertEqual(line["price_override_reason"], "عرض افتتاح الفرع")

    def test_an_unavailable_item_cannot_be_sold(self):
        self.steak.is_available = False
        self.steak.save(update_fields=["is_available"])
        resp = self._post("1000")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير متاح", str(resp.data))

    def test_the_listed_price_passes(self):
        resp = self._post("1000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["price_override_reason"], "")

    def test_a_line_without_a_menu_item_is_unaffected(self):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "T2",
                "lines": [
                    {"description": "صنف حر", "quantity": "1", "unit_price": "50", "tax_rate": "0"}
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class PriceOverrideAuditTests(TestCase):
    """الدلتا: الخصم تحت سعر القائمة لازم يبان في سجل التدقيق بسطر كامل.

    كان الخصم محفوظًا على البند وحده، وسجل التدقيق يحمل الحالة والإجماليات
    فقط — فاللي يسأل «مين خصم وليه» ما يلاقيش إجابة من السجل.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.steak = MenuItem.objects.create(
            company=self.company, name="ستيك", price=Decimal("1000"), category="أكل"
        )

    def _post(self, unit_price, reason=None):
        line = {
            "menu_item": self.steak.pk,
            "description": "ستيك",
            "quantity": "2",
            "unit_price": unit_price,
            "tax_rate": "14",
        }
        if reason is not None:
            line["price_override_reason"] = reason
        return self.client.post(ORDERS_URL, {"table_number": "T1", "lines": [line]}, format="json")

    def _create_log(self, order_id):
        from audit.models import AuditLog

        return AuditLog.objects.filter(
            company=self.company, resource_type="restaurant_order", object_id=order_id, action="create"
        ).latest("id")

    def test_a_discounted_line_is_written_to_the_audit_trail_with_its_reason(self):
        resp = self._post("750", reason="خصم عميل دائم")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = self._create_log(resp.data["id"])
        rows = entry.details.get("price_overrides")
        self.assertEqual(len(rows), 1, entry.details)
        self.assertEqual(rows[0]["item"], "ستيك")
        self.assertEqual(rows[0]["qty"], "2.000")
        self.assertEqual(Decimal(rows[0]["unit_price"]), Decimal("750"))
        self.assertEqual(Decimal(rows[0]["list_price"]), Decimal("1000"))
        self.assertEqual(rows[0]["reason"], "خصم عميل دائم")

    def test_an_order_at_list_price_has_no_override_rows(self):
        resp = self._post("1000")
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = self._create_log(resp.data["id"])
        self.assertNotIn("price_overrides", entry.details)


class PriceOverrideAuditNoiseTests(TestCase):
    """دلتا ٢: سطر التدقيق للتغيير الفعلي فقط.

    `if changes or overrides` كان يكتب سطرًا لكل حفظ حتى بلا تغيير، فيتضخم
    السجل ويصير «عدد التعديلات» مقياسًا كاذبًا. تعديل السبب وحده مش بيظهر في
    changes، فالمقارنة بلقطة قبل/بعد هي اللي تفصل الحالتين.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.steak = MenuItem.objects.create(
            company=self.company, name="ستيك", price=Decimal("1000"), category="أكل"
        )
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "T1",
                "lines": [
                    {
                        "menu_item": self.steak.pk,
                        "description": "ستيك",
                        "quantity": "1",
                        "unit_price": "750",
                        "price_override_reason": "خصم عميل دائم",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.order_id = resp.data["id"]

    def _update_logs(self):
        from audit.models import AuditLog

        return AuditLog.objects.filter(
            company=self.company, resource_type="restaurant_order", object_id=self.order_id, action="update"
        )

    def test_saving_without_a_change_writes_no_audit_line(self):
        before = self._update_logs().count()
        resp = self.client.patch(f"{ORDERS_URL}{self.order_id}/", {"table_number": "T1"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._update_logs().count(), before)

    def test_changing_only_the_reason_writes_an_audit_line(self):
        before = self._update_logs().count()
        resp = self.client.patch(
            f"{ORDERS_URL}{self.order_id}/",
            {
                "lines": [
                    {
                        "menu_item": self.steak.pk,
                        "description": "ستيك",
                        "quantity": "1",
                        "unit_price": "750",
                        "price_override_reason": "خصم موظف",
                        "tax_rate": "14",
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        logs = self._update_logs()
        self.assertEqual(logs.count(), before + 1)
        rows = logs.latest("id").details.get("price_overrides")
        self.assertEqual(rows[0]["reason"], "خصم موظف")
