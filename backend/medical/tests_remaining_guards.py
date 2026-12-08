"""Regression tests for medical branch isolation and prescription lifecycle guards."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.models import Branch
from hr.models import Employee
from retail.models import Stock

from .models import Patient, Visit
from .services import create_visit
from .tests import MedicalBase


class MedicalBranchAndDispenseGuardTests(MedicalBase):
    def test_visit_rejects_doctor_assigned_to_another_branch(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        patient = Patient.objects.get(pk=self.patient["id"])
        with self.assertRaisesMessage(ValueError, "الطبيب لا يتبع فرع الزيارة المختار"):
            create_visit(
                company=self.company,
                branch=other_branch,
                patient=patient,
                doctor=self.doctor,
                visit_date=datetime.date.today(),
            )
        self.assertFalse(Visit.objects.filter(branch=other_branch, patient=patient).exists())

    def test_cancelled_visit_prescription_cannot_be_dispensed(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        Visit.objects.filter(pk=visit["id"]).update(status=Visit.Status.CANCELLED)
        before = Stock.objects.get(branch=self.branch, product=product).quantity
        response = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, before)

    def test_billed_visit_prescription_cannot_be_dispensed(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        invoice = self._make_invoice(visit["id"])
        self._post_invoice(invoice["id"])
        before = Stock.objects.get(branch=self.branch, product=product).quantity
        response = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, before)
