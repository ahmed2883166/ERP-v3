"""بنود إضافة/خصم لكل مريض على فواتير الزيارات."""

from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup

from .models import MedicalInvoiceAdjustmentItem, Patient, VisitInvoice
from .tests import MedicalBase, journal_lines


class MedicalFlexAdjustmentTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.patient_obj = Patient.objects.get(pk=self.patient["id"])
        self.add_item = MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=self.patient_obj,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        self.ded_item = MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=self.patient_obj,
            name="خصم",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )

    def _invoice(self, adjustments="default"):
        visit = self._make_visit()
        body = {"examination_fee": "10000", "invoice_date": self.today}
        if adjustments != "default":
            body["adjustments"] = adjustments
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/create_invoice/", body, format="json")
        return visit, resp

    def test_defaults_totals_journal_snapshot_and_shares(self):
        _, resp = self._invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        # 10000 +500 -200 + tax42 = 10342; coverage 70%
        self.assertEqual(Decimal(resp.data["adjustments_total"]), Decimal("300.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("42.00"))
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("10342.00"))
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.add_item.value = Decimal("9999")
        self.add_item.name = "تغيرت"
        self.add_item.save()
        invoice = VisitInvoice.objects.get(pk=resp.data["id"])
        snap = invoice.adjustments.get(item=self.add_item)
        self.assertEqual((snap.name, snap.amount), ("إضافة", Decimal("500.00")))
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.insurance_share, Decimal("7239.40"))
        self.assertEqual(invoice.patient_share, Decimal("3102.60"))
        lines = journal_lines(invoice.journal_entry)
        self.assertEqual(lines["4310"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00")))
        self.assertEqual(lines["6100"], (Decimal("200.00"), Decimal("0.00")))
        self.assertEqual(lines["2100"], (Decimal("0.00"), Decimal("42.00")))

    def test_explicit_amount_edit_empty_and_reverse_reissue(self):
        visit, resp = self._invoice([{"item": self.add_item.pk, "amount": "100"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        snap_id = resp.data["adjustments_detail"][0]["id"]
        resp = self.client.patch(f"/api/medical/invoice-adjustments/{snap_id}/", {"amount": "150"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = VisitInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.total_amount, Decimal("10171.00"))
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "10000", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("10342.00"))

    def test_non_numeric_negative_other_patient_inactive_and_foreign_account(self):
        for amount in ("abc", "-1"):
            _, resp = self._invoice([{"item": self.add_item.pk, "amount": amount}])
            self.assertEqual(resp.status_code, 400, resp.content)
        other = Patient.objects.create(company=self.company, name="آخر")
        foreign_item = MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=other,
            name="غيره",
            kind="ADDITION",
            value=Decimal("1"),
            account=get_account(self.company, "4200"),
        )
        _, resp = self._invoice([{"item": foreign_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)
        account = get_account(self.company, "4200")
        account.is_active = False
        account.save(update_fields=("is_active",))
        resp = self.client.post(
            "/api/medical/invoice-adjustment-items/",
            {"patient": self.patient_obj.pk, "name": "x", "kind": "ADDITION", "value": "1", "account": account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        _, resp = self._invoice([{"item": self.add_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)
        other_company = create_company_with_setup(name="أخرى")
        seed_default_chart(other_company)
        resp = self.client.post(
            "/api/medical/invoice-adjustment-items/",
            {
                "patient": self.patient_obj.pk,
                "name": "x",
                "kind": "ADDITION",
                "value": "1",
                "account": get_account(other_company, "4200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_used_item_delete_rejected(self):
        self._invoice()
        resp = self.client.delete(f"/api/medical/invoice-adjustment-items/{self.add_item.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
