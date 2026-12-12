"""fixes29 wave6 — assets: `_q` يرفض NaN/Infinity وغير الرقمي، ومتحصلات
الاستبعاد تُفحص قبل المقارنة."""

from decimal import Decimal

from django.test import TestCase

from assets.services import _q


class AssetsQuantityValidationTests(TestCase):
    def test_q_rejects_non_finite_and_non_numeric(self):
        for raw in ("abc", "NaN", "Infinity", "-Infinity", None):
            with self.assertRaises(ValueError, msg=str(raw)):
                _q(raw)

    def test_q_still_rounds_normal_values(self):
        self.assertEqual(_q("10.005"), Decimal("10.01"))
