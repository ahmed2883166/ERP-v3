"""سيناريو نقل شامل: بولصتان لمالكَي عربيتين (فرق سعر + عمولة)،
مصاريف مختلفة، خصم منبع على فاتورة الشركة، احتجاز تأمين، عهدة
سائق، دفعة مقدمة لصاحب عربية، مطالبة عجز، تحصيل جزئي من الشركة
الشاحنة، تسوية مالك وإفراج تأمين — مع مطابقة حسابات 4000 و6100
و1220 و2000 و2320 و1170 و1180 و1100 و1140 و2120."""

from decimal import Decimal

from .tests import LogisticsBase


class TransportFullScenarioTests(LogisticsBase):
    def test_two_waybills_two_owners_expenses_wht_commission_partial_payment(self):
        self.route_price(price="2000")
        # مالك 1: احتجاز تأمين 5%.
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        # بوليصة أ: فرق سعر — عميل 2000، صاحب عربية 1500،
        # ميزان طريق 100 على العميل + مبيت 100 علينا.
        wb_a = self.waybill(client_price="2000", owner_price="1500")
        self.add_addition(wb_a["id"], amount="100")  # ميزان طريق، على العميل
        self.add_addition(wb_a["id"], kind="OVERNIGHT", description="مبيت", amount="100", bearer="USER")
        # بوليصة ب: عمولة 10% — عميل 2000 = صاحب عربية 2000.
        wb_b = self.waybill(
            owner=self.owner2.pk,
            vehicle=None,
            driver=None,
            client_price="2000",
            owner_price="2000",
            pricing_mode="COMMISSION",
            commission_rate="10",
        )
        delivered_a = self.deliver(wb_a["id"])
        delivered_b = self.deliver(wb_b["id"])
        # أ: مستحق صاحب العربية 1500+100+100 = 1700، احتجاز 5% = 85،
        # ربح 400. ب: عمولة 200، مستحق 1800، ربح 200.
        self.assertEqual(delivered_a["owner_gross"], "1700.00")
        self.assertEqual(delivered_a["withholding_amount"], "85.00")
        self.assertEqual(delivered_a["profit_amount"], "400.00")
        self.assertEqual(delivered_b["owner_gross"], "1800.00")
        self.assertEqual(delivered_b["commission_amount"], "200.00")
        # عند التسليم: التكلفة في 6100، مستحق أصحاب عربيات 2000 = 3500.
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("2000"), Decimal("-3500.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))

        # عهدة سائق 300 على بوليصة أ + دفعة مقدمة 200 لصاحب العربية 1.
        resp = self.client.post(
            "/api/logistics/driver-custodies/",
            {
                "waybill": wb_a["id"],
                "driver": self.driver["id"],
                "owner": self.owner.pk,
                "amount": "300",
                "custody_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = resp.data
        resp = self.client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "200",
                "advance_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = resp.data
        self.assertEqual(self.gl("1170"), Decimal("300.00"))
        self.assertEqual(self.gl("1180"), Decimal("200.00"))

        # مطالبة عجز 100 على بوليصة أ تُخصم من التسوية وتُحمَّل على الشركة الشاحنة.
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "branch": self.branch.pk,
                "waybill": wb_a["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "100",
                "reason": "عجز موثق بمحضر",
                "deduction_source": "SETTLEMENT",
                "destination": "SHIPPER",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = resp.data
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{claim['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)

        # فاتورة واحدة للشركة الشاحنة: 2100 + 2000 = 4100،
        # خصم منبع 1% = 41 على حساب 1140.
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb_a["id"], wb_b["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        self.assertEqual(Decimal(invoice["total"]), Decimal("4100.00"))
        resp = self.client.patch(f"/api/retail/invoices/{invoice['id']}/", {"wht_rate": "1"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["wht_amount"]), Decimal("41.00"))
        self.post_invoice(invoice["id"])
        # إيراد 4000 = 4100، عميل 1100 = 4059، تكلفة 6100 = 3500،
        # مؤجل 1220 = 0، خصم منبع مدينة 1140 = 41.
        self.assertEqual(self.gl("4000"), Decimal("-4100.00"))
        self.assertEqual(self.gl("1100"), Decimal("4059.00"))
        self.assertEqual(self.gl("1140"), Decimal("41.00"))
        self.assertEqual(self.gl("6100"), Decimal("3500.00"))
        self.assertEqual(self.gl("1220"), Decimal("0.00"))

        # تحصيل جزئي 1500 من الشركة الشاحنة.
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.shipper.pk,
                "treasury_account": self.treasury.pk,
                "receipt_date": str(self.today),
                "amount": "1500",
                "allocations_input": [{"invoice": invoice["id"], "amount": "1500"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("1100"), Decimal("2559.00"))

        # تسوية مالك 1: 1700 − تأمين 85 − مطالبة 100 − عهدة 200
        # − دفعة مقدمة 200 = 1115، وناقص خصم المنبع ١٪ على (1700 − 85 = 1615)
        # = 16.15 ⇒ 1098.85 صافي مدفوع.
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb_a["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [claim["id"]],
                "custodies": [{"id": custody["id"], "amount": "200"}],
                "advances": [advance["id"]],
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = resp.data
        self.assertEqual(settlement["net_paid"], "1098.85")
        self.assertEqual(settlement["withholding_total"], "85.00")
        self.assertEqual(settlement["wht_base"], "1615.00")
        self.assertEqual(settlement["wht_amount"], "16.15")
        self.assertEqual(self.gl("2130"), Decimal("-16.15"))
        # باقي مستحق أصحاب العربيات = مالك 2 فقط: 1800.
        self.assertEqual(self.gl("2000"), Decimal("-1800.00"))
        self.assertEqual(self.gl("2320"), Decimal("-85.00"))
        self.assertEqual(self.gl("1170"), Decimal("100.00"))  # باقي عهدة السائق
        self.assertEqual(self.gl("1180"), Decimal("0.00"))
        self.assertEqual(self.gl("2120"), Decimal("-100.00"))

        # إفراج التأمين 85 لمالك 1.
        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "amount": "85",
                "release_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["insurance_balance"], "0.00")
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

        # لا قيود بلا توازن في أي مرحلة.
        from accounting.models import JournalLine

        for entry_id in JournalLine.objects.values_list("entry_id", flat=True).distinct():
            lines = JournalLine.objects.filter(entry_id=entry_id)
            self.assertEqual(
                sum((line.debit for line in lines), Decimal("0")),
                sum((line.credit for line in lines), Decimal("0")),
            )
