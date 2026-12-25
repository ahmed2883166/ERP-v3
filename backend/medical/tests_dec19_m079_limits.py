"""M-079: حدود المواعيد والزيارات — طبيب غير نشط، تاريخ ماضٍ/مستقبل، حجز مزدوج.

قبل الإصلاح: حجز في وقت ماضٍ يمرّ، وطبيب مستقيل/موقوف يُحجز له، والمريض
يُحجز مرتين في نفس الفترة عند طبيبين، وزيارة بتاريخ مستقبلي تُقبل.
"""

import datetime

from django.utils import timezone

from medical.models import Appointment, Visit
from medical.tests import MedicalBase


class AppointmentLimitsTests(MedicalBase):
    def _book(self, when, doctor=None, patient=None, duration=30):
        return self.client.post(
            "/api/medical/appointments/",
            {
                "patient": (patient or self.patient)["id"],
                "doctor": (doctor or self.doctor).pk,
                "appointment_date": when.isoformat(),
                "duration_minutes": duration,
            },
            format="json",
        )

    def test_past_appointment_refused(self):
        past = timezone.now() - datetime.timedelta(days=1)
        resp = self._book(past)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("appointment_date", resp.data)

    def test_future_appointment_accepted(self):
        future = timezone.now() + datetime.timedelta(days=2)
        resp = self._book(future)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_resigned_doctor_cannot_be_booked(self):
        self.doctor.status = "resigned"
        self.doctor.save(update_fields=("status",))
        future = timezone.now() + datetime.timedelta(days=2)
        resp = self._book(future)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("doctor", resp.data)

    def test_patient_double_booking_refused(self):
        start = timezone.now() + datetime.timedelta(days=3)
        self.assertEqual(self._book(start).status_code, 201)
        # نفس المريض، نفس الفترة، طبيب آخر.
        other_doctor = self.doctor2
        resp = self._book(start, doctor=other_doctor)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Appointment.objects.filter(patient_id=self.patient["id"]).count(), 1)

    def test_visit_in_future_refused(self):
        future = timezone.localdate() + datetime.timedelta(days=1)
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": str(future),
                "diagnosis": "فحص",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("visit_date", resp.data)

    def test_visit_with_resigned_doctor_refused(self):
        self.doctor.status = "retired"
        self.doctor.save(update_fields=("status",))
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": str(self.today),
                "diagnosis": "فحص",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Visit.objects.filter(patient_id=self.patient["id"]).exists())
