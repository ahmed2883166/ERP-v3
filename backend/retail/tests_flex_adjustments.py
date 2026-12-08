"""بنود إضافة/خصم لكل عميل على فواتير البيع والخدمات."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening

from .models import Product, SalesInvoice, SalesInvoiceAdjustmentItem
from .tests import make_approver, make_company, submit_and_approve_invoice


class SalesFlexAdjustmentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.service = Product.objects.create(
            company=self.company, name="خدمة", sku="SVC1", sale_price=Decimal("10000"), is_service=True
        )
        self.add_item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        self.ded_item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="خصم",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        self.today = str(datetime.date.today())

    def _create(self, adjustments="default"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.service.pk, "quantity": "1", "price": "10000", "tax_rate": "14"}],
        }
        if adjustments != "default":
            body["adjustments"] = adjustments
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _post(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        return self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")

    def test_defaults_totals_journal_and_snapshot(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        # 10000 +500 -200; tax 1400+70-28=1442; total 11742
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("10300.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("1442.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.add_item.value = Decimal("9999")
        self.add_item.name = "تغيرت"
        self.add_item.save()
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        snap = invoice.adjustments.get(item=self.add_item)
        self.assertEqual((snap.name, snap.amount), ("إضافة", Decimal("500.00")))
        resp = self._post(invoice.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        lines = {line.account.code: (line.debit, line.credit) for line in invoice.journal_entry.lines.all()}
        self.assertEqual(lines["1100"], (Decimal("11742.00"), Decimal("0.00")))
        self.assertEqual(lines["4000"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00")))
        self.assertEqual(lines["6100"], (Decimal("200.00"), Decimal("0.00")))
        self.assertEqual(lines["2100"], (Decimal("0.00"), Decimal("1442.00")))

    def test_explicit_amount_edit_and_empty(self):
        resp = self._create([{"item": self.add_item.pk, "amount": "100"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        snap_id = resp.data["adjustments_detail"][0]["id"]
        resp = self.client.patch(f"/api/retail/invoice-adjustments/{snap_id}/", {"amount": "150"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.total, Decimal("11571.00"))  # 10150 + tax1421
        resp = self._create([])
        self.assertEqual(resp.data["adjustments_detail"], [])
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11400.00"))

    def test_reverse_and_reissue_no_duplicate(self):
        resp = self._create()
        invoice_id = resp.data["id"]
        self._post(invoice_id)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["adjustments_detail"]), 2)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))

    def test_non_numeric_negative_other_customer_and_inactive_rejected(self):
        for amount in ("abc", "-1"):
            resp = self._create([{"item": self.add_item.pk, "amount": amount}])
            self.assertEqual(resp.status_code, 400, resp.content)
        other = create_customer_with_opening(company=self.company, name="آخر", opening_balance=0)
        foreign_item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=other,
            name="غيره",
            kind="ADDITION",
            value=Decimal("1"),
            account=get_account(self.company, "4200"),
        )
        resp = self._create([{"item": foreign_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)
        account = get_account(self.company, "4200")
        account.is_active = False
        account.save(update_fields=("is_active",))
        resp = self.client.post(
            "/api/retail/invoice-adjustment-items/",
            {"customer": self.customer.pk, "name": "x", "kind": "ADDITION", "value": "1", "account": account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._create([{"item": self.add_item.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_other_company_account_and_used_item_delete_rejected(self):
        other_company = create_company_with_setup(name="أخرى")
        seed_default_chart(other_company)
        resp = self.client.post(
            "/api/retail/invoice-adjustment-items/",
            {
                "customer": self.customer.pk,
                "name": "x",
                "kind": "ADDITION",
                "value": "1",
                "account": get_account(other_company, "4200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self._create()
        resp = self.client.delete(f"/api/retail/invoice-adjustment-items/{self.add_item.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
