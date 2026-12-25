"""نطاق سعر الخط: صفر أو سالب مرفوض (L-026 — جزء النطاقات)."""

import datetime

from .tests import LogisticsBase


class RoutePriceRangeTests(LogisticsBase):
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

    def test_zero_price_is_refused(self):
        resp = self._post(price="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("price", str(resp.content, "utf-8"))

    def test_negative_price_is_refused(self):
        self.assertEqual(self._post(price="-500").status_code, 400)

    def test_positive_price_is_accepted(self):
        self.assertEqual(self._post(price="1500").status_code, 201)

    def test_model_form_path_also_refuses_zero_price(self):
        # أدمن Django يحفظ عبر ModelForm: الحارس على الموديل يغطيه أيضًا.
        from django.core.exceptions import ValidationError as DjangoValidationError

        from logistics.models import RoutePrice

        row = RoutePrice(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=0,
            effective_from=self.today,
        )
        with self.assertRaises(DjangoValidationError):
            row.full_clean()

    def test_legacy_zero_price_row_can_be_renamed_or_disabled(self):
        from logistics.models import RoutePrice

        row = RoutePrice.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=0,
            effective_from=self.today,
        )
        rename = self.client.patch(f"/api/logistics/route-prices/{row.pk}/", {"origin": "طنطا"}, format="json")
        self.assertEqual(rename.status_code, 200, rename.content)
        disable = self.client.patch(f"/api/logistics/route-prices/{row.pk}/", {"is_active": False}, format="json")
        self.assertEqual(disable.status_code, 200, disable.content)
        zero = self.client.patch(f"/api/logistics/route-prices/{row.pk}/", {"price": "0"}, format="json")
        self.assertEqual(zero.status_code, 400, zero.content)

    def test_invalid_route_price_report_counts_legacy_rows_without_changing_them(self):
        # الصفوف القديمة بسعر صفر تبقى كما هي؛ الأمر يعدّها فقط.
        from io import StringIO

        from django.core.management import call_command

        from logistics.models import RoutePrice

        row = RoutePrice.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=0,
            effective_from=self.today,
        )
        out = StringIO()
        call_command("invalid_route_prices", company=self.company.pk, stdout=out)
        text = out.getvalue()
        self.assertIn("أسعار خطوط غير صالحة (السعر <= 0): 1", text)
        self.assertIn(f"#{row.pk}", text)
        row.refresh_from_db()
        self.assertEqual(row.price, 0)
        self.assertTrue(row.is_active)
