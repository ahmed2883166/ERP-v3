"""fixes29 wave5 — NaN/Infinity في المبالغ، ومعرّفات query params غير الرقمية."""

from django.test import TestCase

from . import services as medical_services
from .tests import MedicalBase


class MoneyValidationTests(TestCase):
    def test_money_rejects_non_finite(self):
        for raw in ("NaN", "Infinity", "-Infinity"):
            with self.assertRaises(ValueError):
                medical_services._money(raw)

    def test_money_still_quantizes_normal_values(self):
        self.assertEqual(str(medical_services._money("150")), "150.00")


class QueryParamValidationTests(MedicalBase):
    def test_non_numeric_patient_filter_is_400(self):
        resp = self.client.get("/api/medical/invoice-adjustment-items/", {"patient": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_non_numeric_invoice_filter_is_400(self):
        resp = self.client.get("/api/medical/invoice-adjustments/", {"invoice": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)
