"""fixes29 batch3: قسط الشهر الأخير لا يكون سالبًا، ومرشحات سجل التدقيق غير الصالحة = 400."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accruals.models import Prepayment
from retail.tests import make_company


class PrepaidLastInstallmentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _prepaid(self, total, months):
        # بلا حفظ: الخاصية تحتاج الإجمالي والمدة وشهر البداية فقط.
        return Prepayment(total_amount=Decimal(total), months=months, start_month=datetime.date(2026, 1, 1))

    def test_last_installment_never_negative(self):
        prepaid = self._prepaid("0.06", 12)
        last = prepaid.amount_for_index(11)
        self.assertGreaterEqual(last, Decimal("0"))
        # مجموع الأشهر كلها لا يتجاوز الإجمالي (كان يتجاوز 0.06 بـ 0.11).
        total = sum((prepaid.amount_for_index(i) for i in range(12)), Decimal("0"))
        self.assertEqual(total, prepaid.total_amount)
        self.assertTrue(all(prepaid.amount_for_index(i) >= 0 for i in range(12)))

    def test_normal_split_unchanged(self):
        prepaid = self._prepaid("1200", 12)
        self.assertEqual(prepaid.amount_for_index(0), Decimal("100.00"))
        self.assertEqual(prepaid.amount_for_index(11), Decimal("100.00"))


class AuditFilterValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_non_numeric_object_id_is_400(self):
        resp = self.client.get("/api/audit/logs/?object_id=abc")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_non_numeric_user_is_400(self):
        resp = self.client.get("/api/audit/logs/?user=abc")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invalid_date_is_400(self):
        for param in ("date_from", "date_to"):
            resp = self.client.get(f"/api/audit/logs/?{param}=not-a-date")
            self.assertEqual(resp.status_code, 400, f"{param} → {resp.status_code}")

    def test_valid_filters_still_work(self):
        resp = self.client.get("/api/audit/logs/?object_id=1&date_from=2026-01-01")
        self.assertEqual(resp.status_code, 200, resp.content)
