"""fixes25 G5: بوابة الشركة في الخدمات الطبية واللوجستيات.

مستخدم شركة «أ» لا يكتب في دفاتر شركة «ب» برقم المستند: كل إجراء
طبي يمر بـ get_object المقيد بالشركة (404)، وكل دالة خدمة تجلب
بـ pk + company إلزاميًا. فحص المورّد (1أ) كان مدمجًا قبل هذه
المجموعة فلم يُعَد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from hr.models import Employee
from logistics.models import Vehicle, Waybill
from logistics.services import release_waybill_invoice, transition_waybill
from medical.models import (
    Appointment,
    InsuranceClaim,
    LabOrder,
    Patient,
    Prescription,
    Visit,
    VisitInvoice,
    VisitPayment,
)
from medical.services import confirm_appointment, post_visit_invoice
from accounting.services import get_account
from medical.tests import make_company
from treasury.models import TreasuryAccount
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier


class MedicalCompanyGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # شركة أخرى كاملة بمستنداتها
        other = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other)
        activate_core_modules(other)
        activate_activity(other, "medical")
        self.other = other
        obranch = other.branches.filter(is_main=True).first()
        self.obranch = obranch
        patient = Patient.objects.create(company=other, name="مريض الشركة الأخرى")
        doctor = Employee.objects.create(
            company=other,
            code="DOC-B",
            full_name_ar="طبيب آخر",
            branch=obranch,
            hire_date=timezone.localdate(),
        )
        self.appt = Appointment.objects.create(
            company=other,
            patient=patient,
            doctor=doctor,
            appointment_date=timezone.now() + datetime.timedelta(days=1),
        )
        self.visit = Visit.objects.create(
            company=other,
            branch=obranch,
            patient=patient,
            doctor=doctor,
            visit_date=timezone.localdate(),
        )
        self.rx = Prescription.objects.create(company=other, visit=self.visit)
        self.lab = LabOrder.objects.create(company=other, visit=self.visit, test_name="تحليل")
        self.invoice = VisitInvoice.objects.create(
            company=other,
            branch=obranch,
            visit=self.visit,
            invoice_date=timezone.localdate(),
            total_amount=Decimal("500"),
        )
        cash = TreasuryAccount.objects.create(
            company=other,
            branch=obranch,
            name="صندوق أخرى",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(other, "1000"),
        )
        self.payment = VisitPayment.objects.create(
            company=other,
            branch=obranch,
            invoice=self.invoice,
            treasury_account=cash,
            payment_date=timezone.localdate(),
            amount=Decimal("100"),
        )
        self.claim = InsuranceClaim.objects.create(
            company=other,
            invoice=self.invoice,
            claimed_amount=Decimal("200"),
            status=InsuranceClaim.Status.SUBMITTED,
        )

    def test_all_medical_actions_404_for_other_company(self):
        urls = [
            f"/api/medical/appointments/{self.appt.pk}/confirm/",
            f"/api/medical/appointments/{self.appt.pk}/cancel/",
            f"/api/medical/appointments/{self.appt.pk}/no_show/",
            f"/api/medical/visits/{self.visit.pk}/cancel/",
            f"/api/medical/prescriptions/{self.rx.pk}/dispense/",
            f"/api/medical/lab-orders/{self.lab.pk}/record_result/",
            f"/api/medical/lab-orders/{self.lab.pk}/cancel/",
            f"/api/medical/visit-invoices/{self.invoice.pk}/post/",
            f"/api/medical/visit-invoices/{self.invoice.pk}/reverse/",
            f"/api/medical/visit-invoices/{self.invoice.pk}/submit_claim/",
            f"/api/medical/visit-payments/{self.payment.pk}/reverse/",
            f"/api/medical/insurance-claims/{self.claim.pk}/decide/",
            f"/api/medical/insurance-claims/{self.claim.pk}/dispute/",
            f"/api/medical/insurance-claims/{self.claim.pk}/resubmit/",
            f"/api/medical/insurance-claims/{self.claim.pk}/settle/",
        ]
        for url in urls:
            resp = self.client.post(url, {}, format="json")
            self.assertEqual(resp.status_code, 404, f"{url} -> {resp.status_code}")
        # لا شيء تغيّر في شركة أخرى
        self.appt.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.BOOKED)
        self.assertEqual(self.invoice.status, VisitInvoice.Status.DRAFT)
        self.assertIsNone(self.invoice.journal_entry_id)

    def test_service_fetch_requires_matching_company(self):
        with self.assertRaises(Appointment.DoesNotExist):
            confirm_appointment(self.appt.pk, company=self.company, actor=self.user)
        with self.assertRaises(VisitInvoice.DoesNotExist):
            post_visit_invoice(self.invoice.pk, company=self.company, actor=self.user)
        # الشركة الصحيحة تمر
        appt = confirm_appointment(self.appt.pk, company=self.other)
        self.assertEqual(appt.status, Appointment.Status.CONFIRMED)

    def test_waybill_service_fetch_requires_matching_company(self):
        shipper = Customer.objects.create(company=self.other, name="شاحن آخر")
        owner = Supplier.objects.create(company=self.other, name="صاحب عربية آخر")
        vehicle = Vehicle.objects.create(company=self.other, owner=owner, branch=self.obranch, plate_number="ب 123")
        waybill = Waybill.objects.create(
            company=self.other,
            branch=self.obranch,
            shipper=shipper,
            owner=owner,
            vehicle=vehicle,
            origin="القاهرة",
            destination="الجيزة",
            pickup_date=timezone.localdate(),
        )
        with self.assertRaises(Waybill.DoesNotExist):
            transition_waybill(waybill.pk, Waybill.Status.CANCELLED, company=self.company)
        with self.assertRaises(Waybill.DoesNotExist):
            release_waybill_invoice(waybill.pk, company=self.company)
        waybill.refresh_from_db()
        self.assertEqual(waybill.status, Waybill.Status.DRAFT)
