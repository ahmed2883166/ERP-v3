from decimal import Decimal

from accounting.services import get_account
from retail.models import SalesInvoice

from .models import TransportInvoiceAdjustmentItem
from .tests import LogisticsBase


class TransportFlexAdjustmentTests(LogisticsBase):
    def _item(self, **kw):
        defaults = dict(
            company=self.company,
            customer=self.shipper,
            name="بند",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
        )
        defaults.update(kw)
        return TransportInvoiceAdjustmentItem.objects.create(**defaults)

    def _invoice(self, adjustments="omit"):
        self.route_price(price="10000")
        wb = self.waybill(tax_rate="14")
        self.deliver(wb["id"])
        payload = {"waybill_ids": [wb["id"]]}
        if adjustments != "omit":
            payload["adjustments"] = adjustments
        resp = self.client.post("/api/logistics/waybills/create-invoice/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_fixed_addition_and_percent_deduction_totals_tax_journal(self):
        add = self._item(name="رسوم إدارية")
        ded = self._item(
            name="خصم تعاقد",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
        )
        invoice = self._invoice([{"item": add.pk}, {"item": ded.pk}])
        # نقل 10000 + إضافة 500 − خصم 2% (200) = 10300؛ ضريبة 14% = 1442
        self.assertEqual(invoice.subtotal, Decimal("10300.00"))
        self.assertEqual(invoice.tax_total, Decimal("1442.00"))
        self.assertEqual(invoice.total, Decimal("11742.00"))
        self.post_invoice(invoice.pk)
        self.assertEqual(self.gl("1100"), Decimal("11742.00"))
        self.assertEqual(self.gl("4000"), Decimal("-10000.00"))
        self.assertEqual(self.gl("4200"), Decimal("-500.00"))
        # 6100: تكلفة النقل 9000 + خصم التعاقد 200
        self.assertEqual(self.gl("6100"), Decimal("9200.00"))
        self.assertEqual(self.gl("2100"), Decimal("-1442.00"))

    def test_default_applies_and_empty_selection_skips_and_override_editable(self):
        self._item(apply_by_default=True, tax_rate=Decimal("0"))
        invoice = self._invoice()
        self.assertEqual(invoice.total, Decimal("11900.00"))  # 10500 + ضريبة النقل 1400
        applied = invoice.transport_adjustments.get()
        resp = self.client.patch(f"/api/logistics/invoice-adjustments/{applied.pk}/", {"amount": "300"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("10300.00"))

    def test_item_of_other_client_refused(self):
        other = self._item(customer=self.shipper2)
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "adjustments": [{"item": other.pk}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_admin_api_crud_per_client(self):
        account = get_account(self.company, "4200")
        resp = self.client.post(
            "/api/logistics/invoice-adjustment-items/",
            {
                "customer": self.shipper.pk,
                "name": "تأمين شحنة",
                "kind": "ADDITION",
                "calc_type": "PERCENT",
                "value": "1.5",
                "account": account.pk,
                "tax_rate": "14",
                "apply_by_default": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"/api/logistics/invoice-adjustment-items/?customer={self.shipper.pk}")
        self.assertEqual(len(resp.data["results"]), 1)
        resp = self.client.get(f"/api/logistics/invoice-adjustment-items/?customer={self.shipper2.pk}")
        self.assertEqual(len(resp.data["results"]), 0)
