"""الحرجة الخمس من تقرير النقل ١٨ ديسمبر — إثبات تنفيذي وتأمين الدفتر.

١) خصم المطالبة على الفاتورة: سقف بمتبقي الفاتورة، فاتورة نقل فقط، ومنع
   عكس فاتورة عليها تسوية قائمة.
٢) مصفوفة «من يتحمل × من دفع» في الإضافات: التركيبات غير المدعومة مرفوضة.
٤) السداد الجزئي للمطالبة مسموح، والشطب لا يمر بلا سبب.
٥) تقرير ربح البوليصة: تكلفة الدفتر من قيود البوليصة، والتوزيع على كل
   بوالص الفاتورة لا على الصفحة المفلترة.
"""

import datetime
from decimal import Decimal

from retail.models import SalesInvoice
from .models import OwnerClaim, OwnerClaimSettlement
from .services import owner_claim_shipper_outstanding, reverse_waybill_costs_for_invoice, waybill_profit_report
from .tests import LogisticsBase


class OwnerClaimSettlementDefenseTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price(price="10000")
        self.waybill_data = self.waybill(owner_price="9000")
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "waybill": self.waybill_data["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "5000",
                "reason": "عجز حمولة",
                "destination": "SHIPPER",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{self.claim_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)

    def _settle(self, payload):
        # المطالبة أنشأها admin، وحارس فصل الأدوار بيرفض أن يعتمد منشئ المستند
        # مستنده بنفسه — فالتسوية تُنشأ بحساب المحاسب، وهو نفس من اعتمد المطالبة.
        self.client.force_authenticate(user=self.accountant)
        try:
            return self.client.post(f"/api/logistics/claims/{self.claim_id}/settle/", payload, format="json")
        finally:
            self.client.force_authenticate(user=self.admin)

    def _deliver_and_invoice(self):
        self.deliver(self.waybill_data["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [self.waybill_data["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        return invoice_id

    def _deduct(self, amount="5000"):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [self.waybill_data["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [{"id": self.claim_id, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_partial_settlement_keeps_the_rest_on_2120_without_write_off(self):
        """السداد الناقص بلا شطب: ٢١٢٠ يبقى دائنًا بالباقي ولا إيراد ٤٢٠٠."""
        self._deliver_and_invoice()
        self._deduct()
        resp = self._settle({"method": "TREASURY", "amount": "3000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("-2000.00"))
        self.assertEqual(self.gl("4200"), Decimal("0.00"))
        claim = OwnerClaim.objects.get(pk=self.claim_id)
        self.assertEqual(owner_claim_shipper_outstanding(claim), Decimal("2000.00"))

        resp = self._settle({"method": "TREASURY", "amount": "2000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2120"), Decimal("0.00"))

    def test_write_off_needs_a_reason_and_cannot_exceed_the_remaining(self):
        self._deliver_and_invoice()
        self._deduct()
        resp = self._settle(
            {"method": "TREASURY", "amount": "4000", "treasury_account": self.treasury.pk, "write_off": True}
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب", str(resp.content, "utf-8"))
        resp = self._settle(
            {
                "method": "TREASURY",
                "amount": "4000",
                "treasury_account": self.treasury.pk,
                "write_off": True,
                "notes": "تنازل موثق عن ١٠٠٠",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("4200"), Decimal("-1000.00"))

    def test_discount_is_capped_by_the_invoice_remaining(self):
        """الخصم لا يتجاوز متبقي الفاتورة: فاتورة تحصّل منها 6,000 لا تُخصم 5,000."""
        invoice_id = self._deliver_and_invoice()
        from retail.models import SalesInvoice, SalesPayment

        SalesPayment.objects.create(
            invoice=SalesInvoice.objects.get(pk=invoice_id),
            treasury_account=self.treasury,
            method="CASH",
            amount=Decimal("6000"),
            payment_date=self.today,
        )
        self._deduct()
        resp = self._settle({"method": "DISCOUNT", "amount": "5000", "sales_invoice": invoice_id})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يتجاوز متبقي الفاتورة", str(resp.content, "utf-8"))
        self.assertFalse(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())

    def test_reversing_an_invoice_with_a_live_claim_settlement_is_refused(self):
        invoice_id = self._deliver_and_invoice()
        self._deduct()
        resp = self._settle({"method": "DISCOUNT", "amount": "5000", "sales_invoice": invoice_id})
        self.assertEqual(resp.status_code, 201, resp.content)
        from retail.models import SalesInvoice

        with self.assertRaisesMessage(ValueError, "تسوية مطالبة قائمة"):
            reverse_waybill_costs_for_invoice(SalesInvoice.objects.get(pk=invoice_id))
        self.assertTrue(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())


class AdditionMatrixDefenseTests(LogisticsBase):
    def test_unsupported_bearer_paid_by_combinations_are_refused(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        for bearer, paid_by in (("CLIENT", "USER"), ("USER", "USER"), ("OWNER", "CLIENT")):
            resp = self.client.post(
                "/api/logistics/waybill-additions/",
                {
                    "waybill": wb["id"],
                    "kind": "ROAD_SCALE",
                    "description": "ميزان",
                    "amount": "100",
                    "bearer": bearer,
                    "charge_date": str(self.today),
                    "paid_by": paid_by,
                    "reimburse_to": "NONE" if bearer == "OWNER" else "OWNER_DRIVER",
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, f"{bearer}/{paid_by}: {resp.content}")
            self.assertIn("غير مدعومة", str(resp.content, "utf-8"))

    def test_supported_combination_is_accepted(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        resp = self.client.post(
            "/api/logistics/waybill-additions/",
            {
                "waybill": wb["id"],
                "kind": "ROAD_SCALE",
                "description": "ميزان",
                "amount": "100",
                "bearer": "OWNER",
                "charge_date": str(self.today),
                "paid_by": "OWNER",
                "reimburse_to": "NONE",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class WaybillProfitReportDefenseTests(LogisticsBase):
    def _invoice(self, waybill_ids):
        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": waybill_ids}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        return resp.data["id"]

    def test_new_waybill_ledger_cost_is_read_from_the_delivery_entry(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        self._invoice([wb["id"]])
        report = waybill_profit_report(self.company)
        row = next(r for r in report["rows"] if r["id"] == wb["id"])
        self.assertEqual(row["ledger_revenue"], "10000.00")
        self.assertEqual(row["ledger_cost"], "9000.00")
        self.assertEqual(row["ledger_profit"], "1000.00")
        self.assertEqual(row["document_profit"], "1000.00")

    def test_revenue_is_allocated_over_all_the_invoice_waybills_not_the_filtered_page(self):
        self.route_price(price="10000")
        # الأقدم أولًا: ترقيم البوليصة يمنع مستندًا بتاريخ يسبق آخر مرحّل.
        second = self.waybill(
            client_price="10000",
            owner_price="9000",
            pickup_date=str(self.today - datetime.timedelta(days=10)),
        )
        first = self.waybill(client_price="10000", owner_price="9000", pickup_date=str(self.today))
        self.deliver(second["id"])
        self.deliver(first["id"])
        self._invoice([first["id"], second["id"]])
        # تقرير بيوم الاستلام الأول فقط: بوليصته تأخذ نصف إيراد الفاتورة
        # (10,000) لا الفاتورة كاملة (20,000).
        report = waybill_profit_report(self.company, date_from=self.today, date_to=self.today)
        self.assertEqual([r["id"] for r in report["rows"]], [first["id"]])
        self.assertEqual(report["rows"][0]["ledger_revenue"], "10000.00")


class ReturnPolicyTests(LogisticsBase):
    """سياسة ١٨/١٢: المرتجع يخفّض الإيراد وحده، والتكلفة والمستحق يبقيان."""

    def _deliver_invoice_post(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        from retail.models import SalesInvoice

        return wb, SalesInvoice.objects.get(pk=invoice_id)

    def _return(self, invoice, quantity="1"):
        line = invoice.lines.get()
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": invoice.branch_id,
                "customer": self.shipper.pk,
                "sales_invoice": invoice.pk,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": line.product_id,
                        "quantity": quantity,
                        "unit_price": str(line.unit_price),
                        "tax_rate": str(line.tax_rate),
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _row(self, waybill_id):
        report = waybill_profit_report(self.company)
        return report, next(r for r in report["rows"] if r["id"] == waybill_id)

    def test_full_return_keeps_cost_and_payable_and_shows_the_loss(self):
        wb, invoice = self._deliver_invoice_post()
        self._return(invoice, quantity="1")
        report, row = self._row(wb["id"])
        self.assertEqual(row["ledger_revenue"], "0.00")
        self.assertEqual(row["returns_total"], "10000.00")
        self.assertEqual(row["ledger_cost"], "9000.00")
        self.assertEqual(row["ledger_profit"], "-9000.00")
        # التكلفة والمستحق كما هما — بلا إعادة توزيع ولا مطالبة تلقائية.
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))
        self.assertEqual(self.gl("2000"), Decimal("-9000.00"))
        self.assertEqual(OwnerClaim.objects.count(), 0)
        self.assertIn("سياسة ١٨ ديسمبر", report["policy_note"])
        # مطابقة التقرير بالدفتر: الإيراد الصافي بعد المرتجع.
        self.assertEqual(Decimal(row["ledger_revenue"]), -(self.gl("4000") + self.gl("4010")))

    def test_partial_return_reduces_revenue_only(self):
        wb, invoice = self._deliver_invoice_post()
        self._return(invoice, quantity="0.5")
        report, row = self._row(wb["id"])
        self.assertEqual(row["returns_total"], "5000.00")
        self.assertEqual(row["ledger_revenue"], "5000.00")
        self.assertEqual(row["ledger_cost"], "9000.00")
        self.assertEqual(row["ledger_profit"], "-4000.00")
        self.assertEqual(self.gl("2000"), Decimal("-9000.00"))
        self.assertEqual(Decimal(row["ledger_revenue"]), -(self.gl("4000") + self.gl("4010")))


class ClaimDiscountMapTests(OwnerClaimSettlementDefenseTests):
    """خصم المطالبة سداد غير نقدي في خريطة السداد — بلا نقد وبلا موديل جديد."""

    def _map(self, invoice_id, **kwargs):
        from retail.services import sales_invoice_payment_map

        return sales_invoice_payment_map(self.company, [SalesInvoice.objects.get(pk=invoice_id)], **kwargs)[invoice_id]

    def _discount(self, invoice_id, amount="5000", write_off=False):
        payload = {"method": "DISCOUNT", "amount": amount, "sales_invoice": invoice_id}
        if write_off:
            payload.update({"write_off": True, "notes": "تنازل موثق"})
        resp = self._settle(payload)
        self.assertEqual(resp.status_code, 201, resp.content)
        return OwnerClaimSettlement.objects.get(pk=resp.data["id"])

    def test_claim_discount_is_counted_without_cash(self):
        invoice_id = self._deliver_and_invoice()
        self._deduct()
        self.treasury.refresh_from_db()
        before = self.treasury.current_balance
        self._discount(invoice_id)
        info = self._map(invoice_id)
        self.assertEqual(info["remaining_amount"], Decimal("5000.00"))
        # المقاصة مش نقد داخل: paid_amount معناها النقد المحصَّل، والخصم
        # بيقلّل المتبقي في عمود لوحده. قبل كده كانت المقاصة تُحسب مدفوعة،
        # فكان تقرير التحصيل يقول دخل ٥٠٠٠ جنيه مفيهم ولا مليم.
        self.assertEqual(info["paid_amount"], Decimal("0.00"))
        self.assertEqual(info["discount_amount"], Decimal("5000.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before)

    def test_reversal_returns_the_invoice_remaining(self):
        from .services import reverse_owner_claim_settlement

        invoice_id = self._deliver_and_invoice()
        self._deduct()
        settlement = self._discount(invoice_id)
        self.assertEqual(self._map(invoice_id)["remaining_amount"], Decimal("5000.00"))
        reverse_owner_claim_settlement(settlement.pk, company=self.company)
        self.assertEqual(self._map(invoice_id)["remaining_amount"], Decimal("10000.00"))

    def test_write_off_is_not_counted_as_an_allocation(self):
        invoice_id = self._deliver_and_invoice()
        self._deduct()
        self._discount(invoice_id, amount="4000", write_off=True)
        # 1100 نقص 4,000 فقط؛ الشطب على 4200 لا يخفّض الذمة.
        self.assertEqual(self._map(invoice_id)["remaining_amount"], Decimal("6000.00"))
        self.assertEqual(self.gl("1100"), Decimal("6000.00"))

    def test_as_of_before_the_settlement_ignores_it(self):
        invoice_id = self._deliver_and_invoice()
        self._deduct()
        self._discount(invoice_id)
        before = self.today - datetime.timedelta(days=1)
        self.assertEqual(self._map(invoice_id, as_of_date=before)["remaining_amount"], Decimal("10000.00"))

    def test_combined_map_matches_the_single_invoice_map(self):
        from retail.services import _payment_map_prefetch, sales_invoice_payment_map

        invoice_id = self._deliver_and_invoice()
        self._deduct()
        self._discount(invoice_id)
        single = self._map(invoice_id)
        prefetched = _payment_map_prefetch(self.company, [self.shipper.pk])
        combined = sales_invoice_payment_map(
            self.company, [SalesInvoice.objects.get(pk=invoice_id)], prefetched=prefetched
        )[invoice_id]
        self.assertEqual(combined["remaining_amount"], single["remaining_amount"])
        self.assertEqual(combined["paid_amount"], single["paid_amount"])

    def test_returned_invoice_nets_the_return_and_the_claim(self):
        invoice_id = self._deliver_and_invoice()
        self._deduct()
        self._discount(invoice_id)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        line = invoice.lines.get()
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": invoice.branch_id,
                "customer": self.shipper.pk,
                "sales_invoice": invoice.pk,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": line.product_id,
                        "quantity": "0.2",
                        "unit_price": str(line.unit_price),
                        "tax_rate": str(line.tax_rate),
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # 10,000 − مرتجع 2,000 − خصم مطالبة 5,000 = 3,000.
        self.assertEqual(self._map(invoice_id)["remaining_amount"], Decimal("3000.00"))
