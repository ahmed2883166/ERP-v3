"""fixes23 G18: سطر روشتة بمنتج مخزني + external=True مرفوض."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from medical.models import Prescription, PrescriptionLine
from medical.tests import MedicalBase


class ExternalProductLineTests(MedicalBase):
    def test_create_prescription_with_product_and_external_refused(self):
        visit = self._make_visit()
        product = self._make_product()
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": visit["id"],
                "lines": [{"product": product.pk, "external": True, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Prescription.objects.count(), 0)

    def test_patch_line_to_external_with_product_refused(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        line_id = rx["lines"][0]["id"]
        resp = self.client.patch(f"/api/medical/prescription-lines/{line_id}/", {"external": True}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PrescriptionLine.objects.get(pk=line_id).external)

    def test_model_clean_and_db_constraint_refuse(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        line = PrescriptionLine.objects.get(prescription_id=rx["id"])
        line.external = True
        with self.assertRaises(ValidationError):
            line.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PrescriptionLine.objects.filter(pk=line.pk).update(external=True)

    def test_external_without_product_still_allowed(self):
        visit = self._make_visit()
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": visit["id"],
                "lines": [{"medicine_name": "دواء خارجي", "external": True, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(resp.data["lines"][0]["external"])
        self.assertIsNone(resp.data["lines"][0]["product"])
