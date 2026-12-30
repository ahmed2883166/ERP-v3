"""بند ٥١ — باقات المرضى وسلفهم ومخصص مطالبات التأمين.

القرار المحاسبي المتحقَّق هنا:
- بيع الباقة إيراد مقدم (2145) لا إيراد: الخدمة لم تُقدَّم. والإيراد
  يُعترف به عند كل استهلاك زيارة (مدين 2145 / دائن 4310).
- سلفة المريض التزام (2145) يُخصم على الفاتورة (مدين 2145 / دائن 1100).
- مخصص مطالبات التأمين (2150) تقدير يقابل 1120، والفرق وحده يُرحَّل عند
  إعادة التقدير.
"""

from decimal import Decimal

from accounting.models import JournalEntry, JournalLine
from accounting.services import DEFAULT_CHART, accounting_settings, get_account
from hr.models import Employee

from .models import (
    ClaimsProvision,
    PatientAdvance,
    PatientAdvanceAllocation,
    PatientPackage,
    PatientPackageConsumption,
    VisitInvoice,
)
from .services import claims_provision_balance, insurance_receivable_open, patient_outstanding
from .tests import MedicalBase


def entry_totals(entry):
    """{كود الحساب: (مدين، دائن)} لقيد واحد."""
    out = {}
    for line in JournalLine.objects.filter(entry=entry).select_related("account"):
        out[line.account.code] = (line.debit, line.credit)
    return out


class PackageBase(MedicalBase):
    def _make_package(self, visits=10, price="1000", name="باقة 10 زيارات"):
        resp = self.client.post(
            "/api/medical/packages/",
            {"name": name, "visits_included": visits, "price": price, "validity_days": 90},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _sell(self, package_id, patient_id=None, treasury=None):
        resp = self.client.post(
            "/api/medical/patient-packages/",
            {
                "branch": self.branch.pk,
                "patient": patient_id or self.patient["id"],
                "package": package_id,
                "treasury_account": (treasury or self.cash).pk,
                "purchase_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data


class PatientPackageTests(PackageBase):
    def test_sale_posts_deferred_revenue_not_income(self):
        package = self._make_package(visits=10, price="1000")
        sale = self._sell(package["id"])
        row = PatientPackage.objects.get(pk=sale["id"])
        totals = entry_totals(row.journal_entry)
        self.assertEqual(totals["1000"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(totals["2145"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertNotIn("4310", totals)
        self.assertEqual(row.remaining_visits, 10)
        self.assertEqual(row.remaining_value, Decimal("1000.00"))

    def test_visit_covered_by_package_recognises_one_unit(self):
        package = self._make_package(visits=10, price="1000")
        sale = self._sell(package["id"])
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"package": sale["id"], "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["examination_fee"]), Decimal("0"))
        posted = self._post_invoice(resp.data["id"])
        # الزيارة مغطاة بالباقة: لا حصة على المريض من رسوم الكشف.
        self.assertEqual(Decimal(posted["patient_share"]), Decimal("0"))
        row = PatientPackage.objects.get(pk=sale["id"])
        self.assertEqual(row.visits_used, 1)
        self.assertEqual(row.remaining_visits, 9)
        consumption = PatientPackageConsumption.objects.get(patient_package=row)
        totals = entry_totals(consumption.journal_entry)
        self.assertEqual(totals["2145"], (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(totals["4310"], (Decimal("0.00"), Decimal("100.00")))

    def test_last_unit_takes_the_rounding_remainder(self):
        package = self._make_package(visits=3, price="1000")
        sale = self._sell(package["id"])
        for _ in range(3):
            visit = self._make_visit()
            resp = self.client.post(
                f"/api/medical/visits/{visit['id']}/create_invoice/",
                {"package": sale["id"], "invoice_date": self.today},
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
            self._post_invoice(resp.data["id"])
        row = PatientPackage.objects.get(pk=sale["id"])
        amounts = list(row.consumptions.order_by("sequence").values_list("amount", flat=True))
        self.assertEqual([str(a) for a in amounts], ["333.33", "333.33", "333.34"])
        self.assertEqual(sum(amounts, Decimal("0")), Decimal("1000.00"))
        self.assertEqual(row.status, PatientPackage.Status.EXHAUSTED)
        self.assertEqual(row.remaining_visits, 0)

    def test_exhausted_package_cannot_cover_another_visit(self):
        package = self._make_package(visits=1, price="300")
        sale = self._sell(package["id"])
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"package": sale["id"], "invoice_date": self.today},
            format="json",
        )
        self._post_invoice(resp.data["id"])
        second = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{second['id']}/create_invoice/",
            {"package": sale["id"], "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reversing_invoice_returns_the_unit(self):
        package = self._make_package(visits=2, price="600")
        sale = self._sell(package["id"])
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"package": sale["id"], "invoice_date": self.today},
            format="json",
        )
        self._post_invoice(resp.data["id"])
        reverse = self.client.post(f"/api/medical/visit-invoices/{resp.data['id']}/reverse/", {}, format="json")
        self.assertEqual(reverse.status_code, 200, reverse.content)
        row = PatientPackage.objects.get(pk=sale["id"])
        self.assertEqual(row.visits_used, 0)
        self.assertEqual(row.remaining_visits, 2)
        self.assertTrue(PatientPackageConsumption.objects.get(patient_package=row).reversed)

    def test_package_of_another_patient_refused(self):
        package = self._make_package()
        sale = self._sell(package["id"])
        other = self.client.post("/api/medical/patients/", {"name": "مريض آخر", "phone": "01000000009"}, format="json")
        self.assertEqual(other.status_code, 201, other.content)
        visit = self._make_visit(patient_id=other.data["id"])
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"package": sale["id"], "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class PatientAdvanceTests(PackageBase):
    def _advance(self, amount="500"):
        resp = self.client.post(
            "/api/medical/patient-advances/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "treasury_account": self.cash.pk,
                "amount": amount,
                "advance_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_advance_posts_liability_not_revenue(self):
        advance = self._advance("500")
        row = PatientAdvance.objects.get(pk=advance["id"])
        totals = entry_totals(row.treasury_transaction.journal_entry)
        self.assertEqual(totals["1000"], (Decimal("500.00"), Decimal("0.00")))
        self.assertEqual(totals["2145"], (Decimal("0.00"), Decimal("500.00")))
        self.assertNotIn("1100", totals)
        self.assertNotIn("4310", totals)
        self.assertEqual(row.remaining_amount, Decimal("500.00"))

    def test_posting_invoice_consumes_advance_automatically(self):
        advance = self._advance("500")
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        posted = self._post_invoice(invoice["id"])
        row = PatientAdvance.objects.get(pk=advance["id"])
        # المريض مغطى تأمينيًا 70%: حصته من فاتورة 300 هي 90، وهي ما تُخصم
        # عليه من السلفة (حصة التأمين تبقى على 1120).
        self.assertEqual(row.allocated_amount, Decimal("90.00"))
        self.assertEqual(row.status, PatientAdvance.Status.PARTIALLY_ALLOCATED)
        allocation = PatientAdvanceAllocation.objects.get(advance=row)
        self.assertEqual(allocation.origin, PatientAdvanceAllocation.Origin.AUTO)
        totals = entry_totals(allocation.journal_entry)
        self.assertEqual(totals["2145"], (Decimal("90.00"), Decimal("0.00")))
        self.assertEqual(totals["1100"], (Decimal("0.00"), Decimal("90.00")))
        # ذمة الفاتورة على المريض صفرت بالسلفة.
        self.assertEqual(patient_outstanding(VisitInvoice.objects.get(pk=posted["id"])), Decimal("0"))

    def test_manual_allocation_cannot_exceed_invoice(self):
        advance = self._advance("500")
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        self._post_invoice(invoice["id"])
        resp = self.client.post(
            f"/api/medical/patient-advances/{advance['id']}/allocate/",
            {"invoice": invoice["id"], "amount": "50"},
            format="json",
        )
        # الفاتورة سُددت تلقائيًا بالسلفة عند الترحيل — لا مستحق يُخصَّص.
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_refund_reduces_liability_and_respects_cap(self):
        advance = self._advance("500")
        resp = self.client.post(
            f"/api/medical/patient-advances/{advance['id']}/refund/",
            {"amount": "200", "refund_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        row = PatientAdvance.objects.get(pk=advance["id"])
        self.assertEqual(row.refunded_amount, Decimal("200.00"))
        self.assertEqual(row.remaining_amount, Decimal("300.00"))
        over = self.client.post(
            f"/api/medical/patient-advances/{advance['id']}/refund/",
            {"amount": "400", "refund_date": self.today},
            format="json",
        )
        self.assertEqual(over.status_code, 400, over.content)

    def test_advance_reversal_is_tagged_as_treasury_reversal(self):
        """عكس السلفة يمرّ من مستند الخزينة: القيد العكسي موسوم treasury_reversal."""
        advance = self._advance("500")

        resp = self.client.post(f"/api/medical/patient-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        row = PatientAdvance.objects.get(pk=advance["id"])
        self.assertTrue(
            JournalEntry.objects.filter(
                company=self.company,
                source_type="treasury_reversal",
                source_id=str(row.treasury_transaction_id),
                status=JournalEntry.Status.POSTED,
            ).exists()
        )

    def test_reverse_advance_refused_while_allocated(self):
        advance = self._advance("500")
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        self._post_invoice(invoice["id"])
        resp = self.client.post(f"/api/medical/patient-advances/{advance['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تخصيصاتها", str(resp.data))

    def test_reverse_allocation_restores_receivable(self):
        advance = self._advance("500")
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        posted = self._post_invoice(invoice["id"])
        allocation = PatientAdvanceAllocation.objects.get(advance_id=advance["id"])
        resp = self.client.post(
            f"/api/medical/patient-advances/{advance['id']}/allocations/{allocation.pk}/reverse/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        row = PatientAdvance.objects.get(pk=advance["id"])
        self.assertEqual(row.allocated_amount, Decimal("0"))
        self.assertEqual(row.remaining_amount, Decimal("500.00"))
        self.assertEqual(patient_outstanding(VisitInvoice.objects.get(pk=posted["id"])), Decimal("90.00"))


class ClaimsProvisionTests(PackageBase):
    def test_account_2150_is_in_default_chart(self):
        codes = {code for code, _name, _kind in DEFAULT_CHART}
        self.assertIn("2150", codes)
        self.assertIn("2145", codes)
        self.assertIn("6490", codes)
        account = get_account(self.company, "2150")
        self.assertEqual(account.code, "2150")

    def test_provision_posts_against_insurance_receivable(self):
        # فاتورة بتغطية 100%: كلها على التأمين 1120.
        patient = self.client.post(
            "/api/medical/patients/",
            {"name": "مريض تأمين كامل", "insurance_coverage_pct": "100", "insurance_company": "التأمين"},
            format="json",
        )
        self.assertEqual(patient.status_code, 201, patient.content)
        visit = self._make_visit(patient_id=patient.data["id"])
        invoice = self._make_invoice(visit["id"], fee="1000")
        self._post_invoice(invoice["id"])
        self.assertEqual(insurance_receivable_open(self.company, self.today), Decimal("1000.00"))
        resp = self.client.post(
            "/api/medical/claims-provisions/",
            {"as_of_date": self.today, "pct": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["target_amount"]), Decimal("100.00"))
        provision = ClaimsProvision.objects.get(pk=resp.data["id"])
        totals = entry_totals(provision.journal_entry)
        self.assertEqual(totals["6490"], (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(totals["2150"], (Decimal("0.00"), Decimal("100.00")))
        self.assertEqual(claims_provision_balance(self.company), Decimal("100.00"))

    def test_reestimate_posts_only_the_difference(self):
        patient = self.client.post(
            "/api/medical/patients/",
            {"name": "مريض تأمين كامل", "insurance_coverage_pct": "100", "insurance_company": "التأمين"},
            format="json",
        )
        visit = self._make_visit(patient_id=patient.data["id"])
        invoice = self._make_invoice(visit["id"], fee="1000")
        self._post_invoice(invoice["id"])
        first = self.client.post(
            "/api/medical/claims-provisions/", {"as_of_date": self.today, "pct": "10"}, format="json"
        )
        self.assertEqual(first.status_code, 201, first.content)
        # نفس التاريخ بنسبة أقل: تخفيض بالمبلغ المتبقي وحده، لا قيد جديد كامل.
        second = self.client.post(
            "/api/medical/claims-provisions/", {"as_of_date": self.today, "pct": "4"}, format="json"
        )
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(claims_provision_balance(self.company), Decimal("40.00"))
        provision = ClaimsProvision.objects.get(pk=second.data["id"])
        totals = entry_totals(provision.journal_entry)
        self.assertEqual(totals["2150"], (Decimal("60.00"), Decimal("0.00")))
        self.assertEqual(totals["6490"], (Decimal("0.00"), Decimal("60.00")))
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="claims_provision").count(), 2)

    def test_settings_link_points_to_provision_account(self):
        settings_row = accounting_settings(self.company)
        settings_row.medical_claims_provision_account = get_account(self.company, "2150")
        settings_row.save(update_fields=["medical_claims_provision_account"])
        resp = self.client.get("/api/accounting/account-settings/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["medical_claims_provision_account_code"], "2150")


class DoctorScreenTests(MedicalBase):
    def test_doctors_endpoint_lists_only_flagged_employees(self):
        Employee.objects.filter(pk=self.doctor.pk).update(is_doctor=True, medical_specialty="باطنة")
        resp = self.client.get("/api/medical/doctors/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        codes = {row["code"] for row in rows}
        self.assertEqual(codes, {"DOC-1"})
        self.assertEqual(rows[0]["medical_specialty"], "باطنة")

    def test_employees_can_be_filtered_by_doctor_flag(self):
        Employee.objects.filter(pk=self.doctor.pk).update(is_doctor=True)
        resp = self.client.get("/api/hr/employees/?is_doctor=true")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual({row["code"] for row in rows}, {"DOC-1"})
