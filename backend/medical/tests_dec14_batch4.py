"""دفعة 14 ديسمبر — الأنشطة (طبي): صرف دواء متتبع (تشغيلة/سيريال).

القاعدة: صرف الدواء من المخزون يمرّ على مسار التتبع نفسه الذي يمرّ عليه
البيع: لا صرف من تشغيلة منتهية، ولا سيريال يبقى «متاحًا» بعد خروجه
للمريض، والسيريال لا يُصرف من فرع آخر.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from medical.models import Appointment, PrescriptionLine
from medical.tests import MedicalBase
from retail.models import Product, ProductSerial
from retail.costing import receive_stock
from retail.tracking import create_serials, receive_batch


class DispenseTrackedMedicineTests(MedicalBase):
    def _tracked_product(self, mode, qty="10", cost="50"):
        product = self._make_product(sku=f"MED-{mode}", cost=cost)
        product.tracking_mode = mode
        product.save(update_fields=["tracking_mode"])
        return product

    def _receive_batch(self, product, number, expiry, qty, cost="50"):
        """تشغيلة مستلمة بالمسار الكامل: كمية + طبقة تكلفة.

        تشغيلة بكمية بلا طبقة = بضاعة بلا تكلفة، وصرفها يُرفض بحق
        (المتاح 0) — فالاستلام هنا يمر على `receive_stock` كمان.
        """
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number=number,
            expiry_date=expiry,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(cost),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(cost),
            source_type="test",
            source_id=f"rx-{number}",
            batch=batch,
        )
        return batch

    def test_batch_tracked_dispense_never_takes_from_expired_batch(self):
        product = self._tracked_product(Product.TrackingMode.BATCH)
        # الاستلام عبر مسار التشغيلة نفسه: تشغيلة بكمية بلا طبقة تكلفة
        # بضاعة بلا تكلفة، وصرفها يُرفض بحق (المتاح 0).
        expired = self._receive_batch(product, "EXP-1", timezone.localdate() - datetime.timedelta(days=30), 5)
        valid = self._receive_batch(product, "OK-1", timezone.localdate() + datetime.timedelta(days=365), 5)
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])

        expired.refresh_from_db()
        valid.refresh_from_db()
        self.assertEqual(expired.quantity, Decimal("5"), "الصرف أخذ من تشغيلة منتهية")
        self.assertEqual(valid.quantity, Decimal("3"))

    def test_batch_tracked_dispense_refused_when_only_expired_stock_remains(self):
        product = self._tracked_product(Product.TrackingMode.BATCH)
        self._receive_batch(product, "EXP-ONLY", timezone.localdate() - datetime.timedelta(days=1), 10)
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PrescriptionLine.objects.filter(prescription_id=rx["id"], dispensed=True).exists())

    def test_serial_tracked_dispense_marks_serials_sold(self):
        product = self._tracked_product(Product.TrackingMode.SERIAL)
        create_serials(
            company=self.company,
            branch=self.branch,
            product=product,
            serial_numbers=["SN-1", "SN-2", "SN-3"],
        )
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])

        sold = list(
            ProductSerial.objects.filter(product=product, status=ProductSerial.Status.SOLD).values_list(
                "serial_number", flat=True
            )
        )
        self.assertEqual(sorted(sold), ["SN-1", "SN-2"])
        self.assertEqual(
            ProductSerial.objects.filter(product=product, status=ProductSerial.Status.AVAILABLE).count(), 1
        )

    def test_serial_tracked_dispense_refused_when_serials_insufficient(self):
        product = self._tracked_product(Product.TrackingMode.SERIAL)
        create_serials(company=self.company, branch=self.branch, product=product, serial_numbers=["SN-1"])
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(ProductSerial.objects.filter(product=product, status=ProductSerial.Status.SOLD).exists())


class ClosedAppointmentEditTests(MedicalBase):
    """موعد تم أو أُلغي أو لم يحضر: لا تعديل لمريضه/طبيبه/تاريخه."""

    def _close(self, appt_id, action):
        resp = self.client.post(f"/api/medical/appointments/{appt_id}/{action}/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_completed_appointment_cannot_be_moved_to_another_patient_or_doctor(self):
        appt = self._make_appointment()
        Appointment.objects.filter(pk=appt["id"]).update(status=Appointment.Status.COMPLETED)
        other = self._make_patient()
        resp = self.client.patch(
            f"/api/medical/appointments/{appt['id']}/",
            {"patient": other["id"], "doctor": self.doctor2.pk, "appointment_date": f"{self.today}T11:00:00Z"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        appt_db = Appointment.objects.get(pk=appt["id"])
        self.assertEqual(str(appt_db.patient_id), str(self.patient["id"]))
        self.assertEqual(appt_db.doctor_id, self.doctor.pk)

    def test_cancelled_appointment_cannot_be_rescheduled(self):
        appt = self._make_appointment()
        self._close(appt["id"], "cancel")
        before = Appointment.objects.get(pk=appt["id"]).appointment_date
        resp = self.client.patch(
            f"/api/medical/appointments/{appt['id']}/",
            {"appointment_date": f"{self.today}T09:00:00Z"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Appointment.objects.get(pk=appt["id"]).appointment_date, before)

    def test_notes_still_editable_after_completion(self):
        appt = self._make_appointment()
        Appointment.objects.filter(pk=appt["id"]).update(status=Appointment.Status.COMPLETED)
        resp = self.client.patch(
            f"/api/medical/appointments/{appt['id']}/",
            {"notes": "المريض طلب متابعة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Appointment.objects.get(pk=appt["id"]).notes, "المريض طلب متابعة")
