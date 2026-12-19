"""اختبارات بحث وفلترة قوائم القطاع الطبي
(?search= / ?status= / ?date_from=&date_to=).

- المرضى: بحث بالاسم/الهاتف/الرقم القومي/شركة التأمين (بلا حالة/تاريخ).
- المواعيد: بحث باسم المريض/هاتفه/اسم الطبيب؛ حالة BOOKED/CONFIRMED/
  COMPLETED/CANCELLED/NO_SHOW؛ تاريخ على الجزء التاريخي من appointment_date.
- الزيارات: بحث برقم الزيارة/اسم المريض/التشخيص؛ حالة OPEN/BILLED/
  CANCELLED؛ تاريخ على visit_date.
- الروشتات: بحث باسم المريض/رقم الزيارة؛ حالة DRAFT/DISPENSED/PARTIAL.
- طلبات الفحوصات: بحث باسم الفحص/اسم المريض/رقم الزيارة؛
  حالة ORDERED/RESULT_READY/CANCELLED.
فواتير الزيارات والتحصيلات والمطالبات خارج النطاق عمدًا.
"""

import datetime

from core.clock import today as clock_today
from medical.tests import MedicalBase


class PatientSearchTests(MedicalBase):
    def test_search_by_name_finds(self):
        resp = self.client.get("/api/medical/patients/?search=محمد")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.patient["id"]])

    def test_search_by_phone_finds(self):
        resp = self.client.get("/api/medical/patients/?search=01000000001")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([p["id"] for p in resp.data["results"]], [self.patient["id"]])

    def test_search_by_insurance_company_finds(self):
        resp = self.client.get("/api/medical/patients/?search=الأهلية")
        self.assertEqual(len(resp.data["results"]), 1)

    def test_search_miss_returns_empty(self):
        resp = self.client.get("/api/medical/patients/?search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])


class AppointmentSearchTests(MedicalBase):
    def setUp(self):
        super().setUp()
        # تواريخ نسبية في المستقبل: M-079 يرفض حجز موعد في يوم ماضٍ،
        # و2026-12-05 صار ماضيًا فكان الـsetUp كله يسقط بـ400.
        self.first_day = clock_today() + datetime.timedelta(days=1)
        self.ahead_day = clock_today() + datetime.timedelta(days=7)
        self.appt1 = self._make_appointment(when=f"{self.first_day.isoformat()}T10:00:00Z")
        self.appt2 = self._make_appointment(doctor_id=self.doctor2.pk, when=f"{self.ahead_day.isoformat()}T11:00:00Z")
        self.client.post(f"/api/medical/appointments/{self.appt2['id']}/cancel/", {}, format="json")

    def _list(self, query=""):
        return self.client.get(f"/api/medical/appointments/{query}")

    def test_search_by_patient_name_finds(self):
        resp = self._list("?search=محمد")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 2)

    def test_search_by_doctor_name_finds(self):
        resp = self._list("?search=سارة")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt2["id"]])

    def test_search_miss_returns_empty(self):
        resp = self._list("?search=غيرموجود")
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("?status=BOOKED")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt1["id"]])
        resp = self._list("?status=CANCELLED")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt2["id"]])

    def test_date_range_includes_same_day_times(self):
        # date_to يوم الموعد نفسه يجب أن يشمل موعد 10:00 صباحًا
        # (appointment_date حقل DateTime — الفلترة على الجزء التاريخي).
        day = self.first_day.isoformat()
        resp = self._list(f"?date_from={day}&date_to={day}")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt1["id"]])
        resp = self._list(f"?date_from={(self.first_day + datetime.timedelta(days=2)).isoformat()}")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt2["id"]])

    def test_combined_search_and_status(self):
        resp = self._list("?search=سارة&status=CANCELLED")
        self.assertEqual([a["id"] for a in resp.data["results"]], [self.appt2["id"]])
        resp = self._list("?search=سارة&status=BOOKED")
        self.assertEqual(resp.data["results"], [])


class VisitSearchTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.visit1 = self._make_visit()
        self.visit2 = self._make_visit()
        # إلغاء الثانية → CANCELLED (الزيارة المفتوحة فقط تُلغى).
        resp = self.client.post(f"/api/medical/visits/{self.visit2['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _list(self, query=""):
        return self.client.get(f"/api/medical/visits/{query}")

    def test_search_by_patient_name_finds(self):
        resp = self._list("?search=محمد")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 2)

    def test_search_by_diagnosis_finds(self):
        resp = self._list("?search=نزلة")
        self.assertEqual(len(resp.data["results"]), 2)

    def test_search_miss_returns_empty(self):
        resp = self._list("?search=غيرموجود")
        self.assertEqual(resp.data["results"], [])

    def test_status_filter(self):
        resp = self._list("?status=OPEN")
        self.assertEqual([v["id"] for v in resp.data["results"]], [self.visit1["id"]])
        resp = self._list("?status=CANCELLED")
        self.assertEqual([v["id"] for v in resp.data["results"]], [self.visit2["id"]])

    def test_date_range_on_visit_date(self):
        resp = self._list(f"?date_from={self.today}&date_to={self.today}")
        self.assertEqual(len(resp.data["results"]), 2)
        resp = self._list("?date_from=2999-01-01")
        self.assertEqual(resp.data["results"], [])

    def test_combined_search_and_status(self):
        resp = self._list("?search=محمد&status=CANCELLED")
        self.assertEqual([v["id"] for v in resp.data["results"]], [self.visit2["id"]])


class PrescriptionAndLabSearchTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.visit = self._make_visit()
        self.product = self._make_product()
        self.rx = self._make_prescription(self.visit["id"], self.product)
        self.lab = self._make_lab(self.visit["id"])

    def test_prescription_search_by_patient_name(self):
        resp = self.client.get("/api/medical/prescriptions/?search=محمد")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r["id"] for r in resp.data["results"]], [self.rx["id"]])
        resp = self.client.get("/api/medical/prescriptions/?search=غيرموجود")
        self.assertEqual(resp.data["results"], [])

    def test_prescription_status_filter(self):
        resp = self.client.get("/api/medical/prescriptions/?status=DRAFT")
        self.assertEqual([r["id"] for r in resp.data["results"]], [self.rx["id"]])
        resp = self.client.get("/api/medical/prescriptions/?status=DISPENSED")
        self.assertEqual(resp.data["results"], [])

    def test_lab_search_by_test_name(self):
        resp = self.client.get("/api/medical/lab-orders/?search=دم")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([o["id"] for o in resp.data["results"]], [self.lab["id"]])
        resp = self.client.get("/api/medical/lab-orders/?search=غيرموجود")
        self.assertEqual(resp.data["results"], [])

    def test_lab_status_filter(self):
        resp = self.client.get("/api/medical/lab-orders/?status=ORDERED")
        self.assertEqual([o["id"] for o in resp.data["results"]], [self.lab["id"]])
        resp = self.client.get("/api/medical/lab-orders/?status=CANCELLED")
        self.assertEqual(resp.data["results"], [])

    def test_prescription_line_search_by_medicine_name(self):
        resp = self.client.get("/api/medical/prescription-lines/?search=باراسيتامول")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 1)
        resp = self.client.get("/api/medical/prescription-lines/?search=غيرموجود")
        self.assertEqual(resp.data["results"], [])
