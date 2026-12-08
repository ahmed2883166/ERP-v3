from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup
from retail.models import SalesInvoice, SalesReturn
from retail.services import reverse_sales_invoice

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

    def _transport_return(self, invoice, unit_price, tax_rate="14"):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": invoice.branch_id,
                "customer": self.shipper.pk,
                "sales_invoice": invoice.pk,
                "return_date": str(self.today),
                # بلا invoice_line عمدًا: هذا مسار مرتجع فاتورة النقل
                # المجمّعة الذي كان يتخطى فحص كمية بند الفاتورة.
                "lines": [
                    {
                        "product": invoice.lines.get().product_id,
                        "quantity": "1",
                        "unit_price": unit_price,
                        "tax_rate": tax_rate,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _balances(self):
        return {code: self.gl(code) for code in ("1100", "2100", "4000", "4200", "6100")}

    def test_second_identical_transport_return_rejected_balances_unchanged(self):
        add = self._item(name="رسوم إدارية")
        ded = self._item(
            name="خصم تعاقد",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
        )
        invoice = self._invoice([{"item": add.pk}, {"item": ded.pk}])
        self.assertEqual(invoice.total, Decimal("11742.00"))
        self.post_invoice(invoice.pk)

        first_id = self._transport_return(invoice, "10300")
        resp = self.client.post(f"/api/retail/returns/{first_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("11742.00"))
        balances = self._balances()

        second_id = self._transport_return(invoice, "10300")
        resp = self.client.post(f"/api/retail/returns/{second_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        second = SalesReturn.objects.get(pk=second_id)
        self.assertEqual(second.status, SalesReturn.Status.DRAFT)
        self.assertIsNone(second.journal_entry_id)
        self.assertEqual(self._balances(), balances)

    def test_partial_transport_returns_capped_cumulatively_at_invoice_total(self):
        invoice = self._invoice([])
        self.assertEqual(invoice.total, Decimal("11400.00"))
        self.post_invoice(invoice.pk)

        for amount in ("6000", "5400"):
            return_id = self._transport_return(invoice, amount, tax_rate="0")
            resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        balances = self._balances()

        excess_id = self._transport_return(invoice, "0.01", tax_rate="0")
        resp = self.client.post(f"/api/retail/returns/{excess_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        excess = SalesReturn.objects.get(pk=excess_id)
        self.assertEqual(excess.status, SalesReturn.Status.DRAFT)
        self.assertIsNone(excess.journal_entry_id)
        self.assertEqual(self._balances(), balances)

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

    def _invoice_for(self, shipper, price, owner_price="9000"):
        self.route_price(shipper=shipper, price=price)
        wb = self.waybill(shipper=shipper.pk, owner_price=owner_price, tax_rate="14")
        self.deliver(wb["id"])
        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"]), wb["id"]

    def test_editing_item_after_invoice_keeps_old_invoice_snapshot(self):
        item = self._item(name="رسوم أصلية", apply_by_default=True)
        invoice, _ = self._invoice_for(self.shipper, "10000")
        self.assertEqual(invoice.total, Decimal("11970.00"))

        resp = self.client.patch(
            f"/api/logistics/invoice-adjustment-items/{item.pk}/",
            {
                "name": "رسوم معدلة",
                "kind": "DEDUCTION",
                "value": "999",
                "account": get_account(self.company, "6100").pk,
                "tax_rate": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        invoice.refresh_from_db()
        applied = invoice.transport_adjustments.get()
        self.assertEqual(invoice.subtotal, Decimal("10500.00"))
        self.assertEqual(invoice.tax_total, Decimal("1470.00"))
        self.assertEqual(invoice.total, Decimal("11970.00"))
        self.assertEqual(applied.name, "رسوم أصلية")
        self.assertEqual(applied.kind, "ADDITION")
        self.assertEqual(applied.amount, Decimal("500.00"))
        self.assertEqual(applied.account.code, "4200")
        self.assertEqual(applied.tax_rate, Decimal("14.0000"))

        self.post_invoice(invoice.pk)
        self.assertEqual(self.gl("4200"), Decimal("-500.00"))
        self.assertEqual(self.gl("1100"), Decimal("11970.00"))

    def test_reverse_and_reissue_does_not_duplicate_adjustment(self):
        self._item(apply_by_default=True, tax_rate=Decimal("0"))
        invoice, waybill_id = self._invoice_for(self.shipper, "10000")
        self.post_invoice(invoice.pk)
        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), created_by=self.admin)
        resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/release-invoice/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": [waybill_id]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        reissued = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(reissued.transport_adjustments.count(), 1)
        self.assertEqual(reissued.transport_adjustments.get().amount, Decimal("500.00"))
        self.assertEqual(reissued.total, Decimal("11900.00"))

        self.post_invoice(reissued.pk)
        self.assertEqual(self.gl("4200"), Decimal("-500.00"))
        self.assertEqual(self.gl("1100"), Decimal("11900.00"))

    def test_two_clients_same_route_keep_own_price_and_agreement(self):
        self._item(name="إضافة الأول", apply_by_default=True, tax_rate=Decimal("0"))
        self._item(
            customer=self.shipper2,
            name="خصم الثاني",
            kind="DEDUCTION",
            value=Decimal("1000"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("0"),
            apply_by_default=True,
        )

        first, _ = self._invoice_for(self.shipper, "10000")
        second, _ = self._invoice_for(self.shipper2, "12000", owner_price="10000")

        self.assertEqual(first.total, Decimal("11900.00"))
        self.assertEqual([a.name for a in first.transport_adjustments.all()], ["إضافة الأول"])
        self.assertEqual(second.subtotal, Decimal("11000.00"))
        self.assertEqual(second.total, Decimal("12680.00"))
        self.assertEqual([a.name for a in second.transport_adjustments.all()], ["خصم الثاني"])

    def test_account_of_another_company_refused(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other_company)
        foreign_account = get_account(other_company, "4200")

        resp = self.client.post(
            "/api/logistics/invoice-adjustment-items/",
            {
                "customer": self.shipper.pk,
                "name": "بند بحساب أجنبي",
                "kind": "ADDITION",
                "calc_type": "FIXED",
                "value": "500",
                "account": foreign_account.pk,
                "tax_rate": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(TransportInvoiceAdjustmentItem.objects.filter(name="بند بحساب أجنبي").exists())

        item = self._item()
        resp = self.client.patch(
            f"/api/logistics/invoice-adjustment-items/{item.pk}/",
            {"account": foreign_account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        item.refresh_from_db()
        self.assertEqual(item.account.company_id, self.company.pk)

        # حتى لو وصل بند بحساب أجنبي لقاعدة البيانات من خارج الواجهة،
        # إنشاء الفاتورة يرفضه ولا يترك فاتورة نصف منشأة.
        self._item(name="بند مزروع", account=foreign_account, apply_by_default=True, tax_rate=Decimal("0"))
        self.route_price(price="10000")
        wb = self.waybill(tax_rate="14")
        self.deliver(wb["id"])
        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb["id"]]}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)
