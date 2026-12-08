"""fixes24 G1: تحقق حدود الشركة بعد مزيج G4 — مريض/موعد وفاتورة شراء."""

import datetime

from django.test import TestCase
from rest_framework.test import APIRequestFactory

from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from core.tests_branch_scoping import make_company
from hr.models import Employee
from medical.models import Appointment, Patient
from medical.serializers import VisitSerializer
from partners.models import Supplier
from purchasing.serializers import PurchaseInvoiceSerializer
from retail.models import Product


class CompanyBoundaryFixes24g1Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(self.other)
        self.other_branch = self.other.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        request = APIRequestFactory().get("/")
        request.user = self.admin
        self.context = {"request": request}
        self.doctor = Employee.objects.create(
            company=self.company, branch=self.branch, code="D1", full_name_ar="طبيب", hire_date=self.today
        )
        self.patient = Patient.objects.create(company=self.company, name="مريضنا")

    def test_visit_patient_other_company_refused(self):
        foreign = Patient.objects.create(company=self.other, name="مريض آخر")
        serializer = VisitSerializer(
            data={
                "branch": self.branch.pk,
                "patient": foreign.pk,
                "doctor": self.doctor.pk,
                "visit_date": str(self.today),
            },
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("patient", serializer.errors)

    def test_visit_appointment_other_company_refused(self):
        foreign_patient = Patient.objects.create(company=self.other, name="مريض آخر")
        foreign_doctor = Employee.objects.create(
            company=self.other,
            branch=self.other_branch,
            code="D9",
            full_name_ar="طبيب آخر",
            hire_date=self.today,
        )
        appointment = Appointment.objects.create(
            company=self.other,
            patient=foreign_patient,
            doctor=foreign_doctor,
            appointment_date=datetime.datetime.now(datetime.UTC),
        )
        serializer = VisitSerializer(
            data={
                "branch": self.branch.pk,
                "patient": self.patient.pk,
                "appointment": appointment.pk,
                "doctor": self.doctor.pk,
                "visit_date": str(self.today),
            },
            context=self.context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("appointment", serializer.errors)

    def _purchase_data(self, supplier, product):
        return {
            "branch": self.branch.pk,
            "supplier": supplier.pk,
            "invoice_date": str(self.today),
            "lines": [{"product": product.pk, "quantity": "1", "unit_cost": "100"}],
        }

    def test_purchase_invoice_supplier_other_company_refused(self):
        supplier = Supplier.objects.create(company=self.other, name="مورّد آخر")
        product = Product.objects.create(company=self.company, name="منتجنا", sku="P1")
        serializer = PurchaseInvoiceSerializer(data=self._purchase_data(supplier, product), context=self.context)
        self.assertFalse(serializer.is_valid())
        self.assertIn("supplier", serializer.errors)

    def test_purchase_invoice_line_product_other_company_refused(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّدنا")
        product = Product.objects.create(company=self.other, name="منتج آخر", sku="P9")
        serializer = PurchaseInvoiceSerializer(data=self._purchase_data(supplier, product), context=self.context)
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)
