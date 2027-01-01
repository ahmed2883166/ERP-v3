"""اختبارات القطاع الطبي: مواعيد وزيارات وروشتات وفحوصات وفواتير وتأمين."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "medical")
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="admin123",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user, roles


def journal_lines(entry):
    """سطور قيد كـ {كود الحساب: (مدين، دائن)}."""
    out = {}
    for line in JournalLine.objects.filter(entry=entry).select_related("account"):
        out[line.account.code] = (line.debit, line.credit)
    return out


class MedicalBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("50000"),
        )
        self.doctor = Employee.objects.create(
            company=self.company,
            code="DOC-1",
            full_name_ar="د. أحمد علي",
            branch=self.branch,
            hire_date=timezone.localdate(),
        )
        self.doctor2 = Employee.objects.create(
            company=self.company,
            code="DOC-2",
            full_name_ar="د. سارة حسن",
            branch=self.branch,
            hire_date=timezone.localdate(),
        )
        self.today = str(timezone.localdate())
        self.patient = self._make_patient()

    def _make_patient(self, coverage="70", insurance="شركة التأمين الأهلية"):
        resp = self.client.post(
            "/api/medical/patients/",
            {
                "name": "محمد أحمد",
                "phone": "01000000001",
                "date_of_birth": "1990-05-10",
                "national_id": "29005101234567",
                "blood_type": "O+",
                "chronic_conditions": "ضغط",
                "allergies": "بنسلين",
                "insurance_company": insurance,
                "insurance_policy_number": "POL-1",
                "insurance_coverage_pct": coverage,
                "emergency_contact_name": "أحمد محمد",
                "emergency_contact_phone": "01000000002",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _make_appointment(self, patient_id=None, doctor_id=None, when=None, duration="30"):
        # التاريخ نسبي من ساعة البرنامج: موعد بيوم ماضٍ يرفضه حارس M-079
        when = when or f"{self.today}T10:00:00Z"
        resp = self.client.post(
            "/api/medical/appointments/",
            {
                "patient": patient_id or self.patient["id"],
                "doctor": doctor_id or self.doctor.pk,
                "appointment_date": when,
                "duration_minutes": duration,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _make_visit(self, appointment_id=None, patient_id=None):
        payload = {
            "branch": self.branch.pk,
            "patient": patient_id or self.patient["id"],
            "doctor": self.doctor.pk,
            "visit_date": self.today,
            "diagnosis_code": "J06.9",
            "diagnosis": "نزلة برد حادة",
            "temperature": "38.5",
            "pulse": 88,
            "blood_pressure": "120/80",
            "weight_kg": "75.50",
        }
        if appointment_id:
            payload["appointment"] = appointment_id
        resp = self.client.post("/api/medical/visits/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _make_product(self, sku="MED-1", sale="100", cost="50"):
        product = Product.objects.create(
            company=self.company,
            name="باراسيتامول 500",
            sku=sku,
            purchase_price=Decimal(cost),
            sale_price=Decimal(sale),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal(cost),
            source_type="test",
            source_id=f"{sku}-recv",
        )
        return product

    def _make_lab(self, visit_id, price="150", name="تحليل دم شامل"):
        resp = self.client.post(
            "/api/medical/lab-orders/",
            {
                "visit": visit_id,
                "kind": "LAB",
                "test_name": name,
                "price": price,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _make_prescription(self, visit_id, product, qty="2"):
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": visit_id,
                "lines": [
                    {
                        "product": product.pk,
                        "dosage": "قرص كل 8 ساعات",
                        "duration": "5 أيام",
                        "quantity": qty,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _dispense(self, rx_id):
        """صرف من الـAPI، مع تأكيد تحذير التشغيلات بلا طبقات تكلفة.

        الصرف بيرد 409 لو فيه تشغيلة بلا طبقات؛ الشاشة تعرض الأسماء
        وتعيد الطلب بتأكيد — الاختبارات اللي مش بتقيس التحذير نفسه
        بتأكّد زي المستخدم بالظبط.
        """
        url = f"/api/medical/prescriptions/{rx_id}/dispense/"
        resp = self.client.post(url, {}, format="json")
        if resp.status_code == 409:
            resp = self.client.post(url, {"confirm_missing_batch_layers": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _make_invoice(self, visit_id, fee="200"):
        resp = self.client.post(
            f"/api/medical/visits/{visit_id}/create_invoice/",
            {"examination_fee": fee, "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _post_invoice(self, invoice_id):
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _record_result(self, lab_id, result="طبيعي"):
        resp = self.client.post(
            f"/api/medical/lab-orders/{lab_id}/record_result/", {"result_text": result}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _full_visit(self, fee="200", lab_price="150"):
        """زيارة كاملة: فحص بنتيجة جاهزة + روشتة مصروفة + فاتورة مرحّلة."""
        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price=lab_price)
        self._record_result(lab["id"])
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        self._dispense(rx["id"])
        invoice = self._make_invoice(visit["id"], fee=fee)
        posted = self._post_invoice(invoice["id"])
        return visit, posted, product


class PatientTests(MedicalBase):
    def test_patient_created_with_insurance_fields(self):
        self.assertEqual(self.patient["blood_type"], "O+")
        self.assertEqual(self.patient["insurance_coverage_pct"], "70.00")
        self.assertEqual(self.patient["emergency_contact_phone"], "01000000002")

    def test_coverage_over_100_refused(self):
        resp = self.client.post(
            "/api/medical/patients/",
            {
                "name": "مريض آخر",
                "insurance_coverage_pct": "150",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_patient_with_visits_cannot_be_deleted(self):
        self._make_visit()
        resp = self.client.delete(f"/api/medical/patients/{self.patient['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)


class AppointmentTests(MedicalBase):
    def test_double_booking_same_doctor_refused(self):
        self._make_appointment(when=f"{self.today}T10:00:00Z")
        resp = self.client.post(
            "/api/medical/appointments/",
            {
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "appointment_date": f"{self.today}T10:15:00Z",
                "duration_minutes": "30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_adjacent_slot_allowed(self):
        self._make_appointment(when=f"{self.today}T10:00:00Z")
        resp = self.client.post(
            "/api/medical/appointments/",
            {
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "appointment_date": f"{self.today}T10:30:00Z",
                "duration_minutes": "30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_same_slot_different_doctor_allowed(self):
        # M-079: نفس المريض في نفس الفترة مرفوض (حجز مزدوج) — الاختبار
        # لمريض آخر عند طبيب آخر في نفس الفترة.
        self._make_appointment(when=f"{self.today}T10:00:00Z")
        other_patient = self._make_patient(coverage="0", insurance="")
        resp = self.client.post(
            "/api/medical/appointments/",
            {
                "patient": other_patient["id"],
                "doctor": self.doctor2.pk,
                "appointment_date": f"{self.today}T10:00:00Z",
                "duration_minutes": "30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_cancelled_appointment_frees_slot(self):
        appt = self._make_appointment(when=f"{self.today}T10:00:00Z")
        resp = self.client.post(f"/api/medical/appointments/{appt['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/medical/appointments/",
            {
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "appointment_date": f"{self.today}T10:00:00Z",
                "duration_minutes": "30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_confirm_then_no_show_flow(self):
        appt = self._make_appointment()
        resp = self.client.post(f"/api/medical/appointments/{appt['id']}/confirm/", {}, format="json")
        self.assertEqual(resp.data["status"], "CONFIRMED")
        resp = self.client.post(f"/api/medical/appointments/{appt['id']}/no_show/", {}, format="json")
        self.assertEqual(resp.data["status"], "NO_SHOW")

    def test_cancel_completed_appointment_refused(self):
        appt = self._make_appointment()
        self._make_visit(appointment_id=appt["id"])
        resp = self.client.post(f"/api/medical/appointments/{appt['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class VisitTests(MedicalBase):
    def test_visit_from_appointment_completes_it(self):
        appt = self._make_appointment()
        visit = self._make_visit(appointment_id=appt["id"])
        self.assertEqual(visit["number"], "VST-00001")
        self.assertEqual(visit["status"], "OPEN")
        appt_now = self.client.get(f"/api/medical/appointments/{appt['id']}/").data
        self.assertEqual(appt_now["status"], "COMPLETED")

    def test_one_visit_per_appointment(self):
        appt = self._make_appointment()
        self._make_visit(appointment_id=appt["id"])
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "appointment": appt["id"],
                "visit_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_walk_in_visit_without_appointment(self):
        visit = self._make_visit()
        self.assertEqual(visit["appointment"], None)
        self.assertEqual(visit["diagnosis_code"], "J06.9")

    def test_visit_from_other_patient_appointment_refused(self):
        other = self._make_patient()
        appt = self._make_appointment(patient_id=other["id"])
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "appointment": appt["id"],
                "visit_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class PrescriptionTests(MedicalBase):
    def test_dispense_decrements_stock_and_posts_cogs(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        dispensed = self._dispense(rx["id"])
        self.assertEqual(dispensed["status"], "DISPENSED")
        stock = Stock.objects.get(branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("8"))
        lines = dispensed["lines"]
        self.assertEqual(lines[0]["dispensed"], True)
        self.assertEqual(lines[0]["total_cost"], "100.00")
        # قيد تكلفة البضاعة: مدين 5000 / دائن 1200 بمقدار 100
        cogs = JournalEntry.objects.filter(
            source_type="prescription_dispense",
            description__contains=visit["number"],
        ).first()
        self.assertIsNotNone(cogs)
        self.assertEqual(journal_lines(cogs)["5000"], (Decimal("100"), Decimal("0")))
        self.assertEqual(journal_lines(cogs)["1200"], (Decimal("0"), Decimal("100")))

    def test_dispense_out_of_stock_refused_and_nothing_consumed(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="20")
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        stock = Stock.objects.get(branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("10"))
        rx_now = self.client.get(f"/api/medical/prescriptions/{rx['id']}/").data
        self.assertEqual(rx_now["status"], "DRAFT")

    def test_external_only_prescription_needs_no_stock(self):
        visit = self._make_visit()
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": visit["id"],
                "lines": [
                    {
                        "medicine_name": "دواء نادر غير مخزّن",
                        "dosage": "قرص يوميًا",
                        "duration": "10 أيام",
                        "quantity": "1",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        dispensed = self._dispense(resp.data["id"])
        self.assertEqual(dispensed["status"], "PARTIAL")
        self.assertFalse(JournalEntry.objects.filter(source_type="prescription_dispense").exists())

    def test_dispense_twice_refused(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        self._dispense(rx["id"])
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_dispense_uses_total_stock_across_warehouses(self):
        from warehouses.models import Warehouse

        visit = self._make_visit()
        product = Product.objects.create(
            company=self.company,
            name="دواء موزع",
            sku="MED-SPLIT",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        warehouses = [
            Warehouse.objects.create(
                company=self.company, branch=self.branch, code="MED-A", name="مخزن أ", is_default=True
            ),
            Warehouse.objects.create(company=self.company, branch=self.branch, code="MED-B", name="مخزن ب"),
        ]
        for warehouse, cost in zip(warehouses, ("40", "60"), strict=True):
            receive_stock(
                company=self.company,
                branch=self.branch,
                warehouse=warehouse,
                product=product,
                quantity=Decimal("1"),
                unit_cost=Decimal(cost),
                source_type="test",
                source_id=f"split-{warehouse.code}",
            )
        rx = self._make_prescription(visit["id"], product, qty="2")
        dispensed = self._dispense(rx["id"])
        self.assertEqual(dispensed["status"], "DISPENSED")
        self.assertEqual(dispensed["lines"][0]["total_cost"], "100.00")
        self.assertEqual(
            list(Stock.objects.filter(product=product).order_by("warehouse__code").values_list("quantity", flat=True)),
            [Decimal("0.000"), Decimal("0.000")],
        )


class LabOrderTests(MedicalBase):
    def test_record_result(self):
        visit = self._make_visit()
        order = self._make_lab(visit["id"])
        resp = self.client.post(
            f"/api/medical/lab-orders/{order['id']}/record_result/",
            {"result_text": "الهيموجلوبين 13.5 — طبيعي", "attachment_ref": "/files/lab-1.pdf"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "RESULT_READY")

    def test_cancel_ordered_lab_ok(self):
        visit = self._make_visit()
        order = self._make_lab(visit["id"])
        resp = self.client.post(f"/api/medical/lab-orders/{order['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.data["status"], "CANCELLED")

    def test_cancel_billed_lab_refused(self):
        visit, posted, _ = self._full_visit()
        orders = self.client.get("/api/medical/lab-orders/").data["results"]
        order = [o for o in orders if o["visit"] == visit["id"]][0]
        resp = self.client.post(f"/api/medical/lab-orders/{order['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class VisitInvoiceTests(MedicalBase):
    def test_invoice_lines_and_journal_split(self):
        # كشف 200 + تحليل 150 + دواء 2×100 = 550؛ تغطية 70% →
        # مريض 165 + تأمين 385.
        _, posted, _ = self._full_visit()
        self.assertEqual(posted["status"], "POSTED")
        self.assertEqual(posted["number"], "MINV-00001")
        self.assertEqual(posted["total_amount"], "550.00")
        self.assertEqual(posted["patient_share"], "165.00")
        self.assertEqual(posted["insurance_share"], "385.00")
        self.assertEqual(posted["insurance_coverage_pct"], "70.00")
        kinds = [l["kind"] for l in posted["lines"]]
        self.assertEqual(kinds, ["EXAMINATION", "LAB", "MEDICINE"])
        entry = JournalEntry.objects.get(pk=posted["journal_entry"])
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = journal_lines(entry)
        self.assertEqual(lines["1100"], (Decimal("165"), Decimal("0")))
        self.assertEqual(lines["1120"], (Decimal("385"), Decimal("0")))
        self.assertEqual(lines["4310"], (Decimal("0"), Decimal("550")))

    def test_ordered_lab_without_result_is_not_billed(self):
        # سياسة الفوترة: المحاسبة عند تنفيذ الفحص لا عند طلبه —
        # فحص مطلوب بلا نتيجة لا يدخل الفاتورة.
        visit = self._make_visit()
        self._make_lab(visit["id"], price="500")
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        self._dispense(rx["id"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        # كشف 200 + دواء 200 فقط؛ التحليل 500 خارج الفاتورة.
        self.assertEqual(posted["total_amount"], "400.00")
        kinds = [l["kind"] for l in posted["lines"]]
        self.assertEqual(kinds, ["EXAMINATION", "MEDICINE"])

    def test_result_ready_lab_is_billed(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="500")
        self._record_result(lab["id"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        self.assertEqual(posted["total_amount"], "700.00")
        kinds = [l["kind"] for l in posted["lines"]]
        self.assertEqual(kinds, ["EXAMINATION", "LAB"])

    def test_no_double_billing(self):
        visit = self._make_visit()
        self._make_invoice(visit["id"])
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "200", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invoice_without_insurance_is_all_patient(self):
        patient = self._make_patient(coverage="0", insurance="")
        visit = self._make_visit(patient_id=patient["id"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        self.assertEqual(posted["patient_share"], "200.00")
        self.assertEqual(posted["insurance_share"], "0.00")
        entry = JournalEntry.objects.get(pk=posted["journal_entry"])
        lines = journal_lines(entry)
        self.assertEqual(lines["1100"], (Decimal("200"), Decimal("0")))
        self.assertNotIn("1120", lines)

    def test_reverse_invoice_before_claim_or_payment(self):
        visit, posted, _ = self._full_visit()
        # الزيارة الكاملة فيها دواء مصروف، فالعكس يمر بمسار الشطب الصريح
        # بسببه (MD-01) لا بعكس صامت يُبقي التكلفة في 5000.
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/reverse/",
            {"write_off_dispensed_medicine": True, "write_off_reason": "إلغاء الفاتورة بعد صرف الدواء"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        visit_now = self.client.get(f"/api/medical/visits/{visit['id']}/").data
        self.assertEqual(visit_now["status"], "OPEN")

    def test_reverse_refused_after_payment(self):
        _, posted, _ = self._full_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_refused_after_claim_submitted(self):
        _, posted, _ = self._full_visit()
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_cancel_billed_visit_refused(self):
        visit, posted, _ = self._full_visit()
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class PaymentTests(MedicalBase):
    def test_patient_payment_capped_at_share(self):
        _, posted, _ = self._full_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "200",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_patient_collect_and_reverse(self):
        _, posted, _ = self._full_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "165",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100165"))
        payment_id = resp.data["id"]
        resp = self.client.post(f"/api/medical/visit-payments/{payment_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))

    def test_insurance_collect_requires_approved_claim(self):
        _, posted, _ = self._full_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_payment_uses_reversal_date_and_keeps_original(self):
        from medical.models import VisitPayment

        # فاتورة 1 مايو وتحصيل 15 مايو: تاريخ أصلي ماضٍ يسبق اليوم
        # (قاعدة بند 39: لا تحصيل قبل تاريخ فاتورته).
        # سنة سابقة: بلا ذلك يصبح ١ مايو/١٥ مايو تواريخ مستقبلية في أول
        # يناير، فيرفضها حارس «لا مستند بتاريخ لم يأت بعد». (فترة السنة
        # السابقة مفتوحة في إعداد الاختبارات.)
        year = timezone.localdate().year - 1
        self.today = str(datetime.date(year, 5, 1))
        _, posted, _ = self._full_visit()
        original_date = datetime.date(year, 5, 15)
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": str(original_date),
                "amount": "165",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/medical/visit-payments/{resp.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        payment = VisitPayment.objects.get(pk=resp.data["id"])
        # تاريخ التحصيل الأصلي محفوظ، والعكس بتاريخ تنفيذه الفعلي
        # (تحصيل ديسمبر المعكوس في يناير يُسجَّل في يناير).
        self.assertEqual(payment.payment_date, original_date)
        reversal_date = max(timezone.localdate(), original_date)
        self.assertEqual(payment.reversal_transaction.transaction_date, reversal_date)
        self.assertEqual(payment.reversal_transaction.journal_entry.entry_date, reversal_date)


class InsuranceClaimTests(MedicalBase):
    def _submit(self, invoice_id):
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice_id}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_submit_claim_without_insurance_share_refused(self):
        patient = self._make_patient(coverage="0", insurance="")
        visit = self._make_visit(patient_id=patient["id"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_full_approval_then_collect_insurance(self):
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.assertEqual(claim["number"], "CLM-00001")
        self.assertEqual(claim["claimed_amount"], "385.00")
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "APPROVED"}, format="json"
        )
        self.assertEqual(resp.data["status"], "APPROVED")
        self.assertEqual(resp.data["approved_amount"], "385.00")
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "385",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100385"))

    def test_rejection_moves_amount_back_to_patient(self):
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "REJECTED", "decision_notes": "خارج التغطية"},
            format="json",
        )
        self.assertEqual(resp.data["status"], "REJECTED")
        self.assertEqual(resp.data["approved_amount"], "0.00")
        invoice_now = self.client.get(f"/api/medical/visit-invoices/{posted['id']}/").data
        self.assertEqual(invoice_now["patient_share"], "550.00")
        self.assertEqual(invoice_now["insurance_share"], "0.00")
        # قيد إعادة التصنيف على المطالبة نفسها
        from medical.models import InsuranceClaim

        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        self.assertIsNotNone(claim_obj.journal_entry)
        lines = journal_lines(claim_obj.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("385"), Decimal("0")))
        self.assertEqual(lines["1120"], (Decimal("0"), Decimal("385")))
        # المريض يستطيع الآن دفع المبلغ كاملًا
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "550",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_partial_approval_splits_amounts(self):
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        self.assertEqual(resp.data["status"], "PARTIALLY_APPROVED")
        invoice_now = self.client.get(f"/api/medical/visit-invoices/{posted['id']}/").data
        # المرفوض 185 عاد على المريض: 165 + 185 = 350؛ التأمين 200.
        self.assertEqual(invoice_now["patient_share"], "350.00")
        self.assertEqual(invoice_now["insurance_share"], "200.00")
        # تحصيل التأمين مقيّد بالمعتمَد 200
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "201",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "200",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_rejection_journal_uses_decision_date(self):
        from medical.models import InsuranceClaim, VisitInvoice

        _, posted, _ = self._full_visit()
        # سنة سابقة: ١٥ مايو في السنة الحالية قد تكون مستقبلية في أول يناير.
        original_date = datetime.date(timezone.localdate().year - 1, 5, 15)
        VisitInvoice.objects.filter(pk=posted["id"]).update(invoice_date=original_date)
        claim = self._submit(posted["id"])
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "REJECTED"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        self.assertEqual(claim_obj.journal_entry.entry_date, timezone.localdate())
        self.assertEqual(claim_obj.decision_date, timezone.localdate())

    def test_claim_visible_on_visit(self):
        visit, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.assertEqual(claim["status"], "SUBMITTED")
        claims = self.client.get("/api/medical/insurance-claims/").data["results"]
        mine = [c for c in claims if c["invoice"] == posted["id"]]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["number"], "CLM-00001")

    def _collect(self, invoice_id, kind, amount):
        resp = self.client.post(
            f"/api/medical/visit-invoices/{invoice_id}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": kind,
                "payment_date": self.today,
                "amount": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_settle_after_full_collection(self):
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "APPROVED"}, format="json"
        )
        # التسوية مرفوضة قبل اكتمال التحصيل.
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/settle/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self._collect(posted["id"], "INSURANCE", "385")
        self._collect(posted["id"], "PATIENT", "165")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/settle/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SETTLED")
        self.assertEqual(resp.data["settlement_date"], self.today)

    def test_reject_resubmit_reapprove_restores_shares(self):
        # مثال المراجعة: اعتماد 8000 وتحصيله ثم عكس التحصيل يعيد
        # المستحق 8000 — هنا بنفس الآلية على 385: رفض ثم إعادة
        # تقديم ثم اعتماد كامل وتحصيل.
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "REJECTED", "decision_notes": "خارج التغطية"},
            format="json",
        )
        invoice_now = self.client.get(f"/api/medical/visit-invoices/{posted['id']}/").data
        self.assertEqual(invoice_now["patient_share"], "550.00")
        self.assertEqual(invoice_now["insurance_share"], "0.00")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        self.assertEqual(resp.data["resubmission_count"], 1)
        # الحصص عادت كما قبل الرفض، وقيد إعادة التصنيف معكوس.
        invoice_now = self.client.get(f"/api/medical/visit-invoices/{posted['id']}/").data
        self.assertEqual(invoice_now["patient_share"], "165.00")
        self.assertEqual(invoice_now["insurance_share"], "385.00")
        from medical.models import InsuranceClaim

        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        self.assertIsNone(claim_obj.journal_entry)
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "APPROVED"}, format="json"
        )
        self.assertEqual(resp.data["status"], "APPROVED")
        self._collect(posted["id"], "INSURANCE", "385")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/settle/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_dispute_partial_then_resubmit_and_full_approve(self):
        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/dispute/",
            {"decision_notes": "الاعتراض على المبلغ المعتمَد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DISPUTED")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["resubmission_count"], 1)
        # إعادة التقديم عكست قيد إعادة التصنيف الجزئي (185).
        invoice_now = self.client.get(f"/api/medical/visit-invoices/{posted['id']}/").data
        self.assertEqual(invoice_now["patient_share"], "165.00")
        self.assertEqual(invoice_now["insurance_share"], "385.00")
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "APPROVED"}, format="json"
        )
        self.assertEqual(resp.data["status"], "APPROVED")
        self.assertEqual(resp.data["approved_amount"], "385.00")
        self._collect(posted["id"], "INSURANCE", "385")

    def test_resubmission_approval_below_collected_refused(self):
        # fixes9 بند 10: مطالبة 385 اعتُمد منها 200 وحُصِّلت، ثم
        # اعتراض وإعادة تقديم واعتماد 100 فقط — القرار يُرفض صراحة
        # حتى تُرد الزيادة، وذمة التأمين 1120 لا تصبح سالبة أبدًا.
        from accounting.services import effective_journal_lines
        from medical.models import InsuranceClaim
        from medical.services import insurance_outstanding
        from medical.models import VisitInvoice

        _, posted, _ = self._full_visit()
        claim = self._submit(posted["id"])
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        payment = self._collect(posted["id"], "INSURANCE", "200")
        self.client.post(f"/api/medical/insurance-claims/{claim['id']}/dispute/", {}, format="json")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "100"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("200", str(resp.data))
        self.assertIn("100", str(resp.data))
        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        self.assertEqual(claim_obj.status, InsuranceClaim.Status.SUBMITTED)
        self.assertIsNone(claim_obj.approved_amount)
        # 1120 = 185 (385 − تحصيل 200) — موجب، لا سالب.
        lines = effective_journal_lines(self.company).filter(account__code="1120")
        balance_1120 = sum((line.debit - line.credit for line in lines), Decimal("0"))
        self.assertEqual(balance_1120, Decimal("185"))

        # بعد عكس التحصيل (رد الزيادة) يُسجَّل القرار ويطابق الدليل:
        # اعتماد 100 → مرفوض 285 على المريض، و1120 = 100 مستحق.
        resp = self.client.post(f"/api/medical/visit-payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "100"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        lines = effective_journal_lines(self.company).filter(account__code="1120")
        balance_1120 = sum((line.debit - line.credit for line in lines), Decimal("0"))
        self.assertEqual(balance_1120, Decimal("100"))
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(insurance_outstanding(invoice), Decimal("100"))


class PermissionTests(MedicalBase):
    def test_viewer_cannot_post_invoice(self):
        viewer = User.objects.create_user(
            username="viewer",
            password="viewer123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(viewer, self.roles["viewer"], self.company, self.branch)
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"])
        self.client.force_authenticate(user=viewer)
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.get(f"/api/medical/visit-invoices/{invoice['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_viewer_cannot_create_patient(self):
        viewer = User.objects.create_user(
            username="viewer2",
            password="viewer123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(viewer, self.roles["viewer"], self.company, self.branch)
        self.client.force_authenticate(user=viewer)
        resp = self.client.post(
            "/api/medical/patients/",
            {
                "name": "مريض جديد",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
