"""مطابقة نقل شاملة: بوالص فرق سعر وعمولة لمالكين، فاتورة مجمعة
لشركة شاحنة واحدة، تحصيل كامل، ودفع أصحاب العربيات مع بقاء احتجاز
التأمين التزامًا في 2320 — ثم مطابقة الأستاذ والخزينة والربح."""

from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import effective_journal_lines

from .models import OwnerSettlement, Waybill
from .tests import LogisticsBase


class TransportReconciliationTests(LogisticsBase):
    def _agreement(self, owner, rate):
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": rate,
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _settle(self, owner, waybill_ids):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": owner.pk,
                "waybill_ids": waybill_ids,
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_spread_and_commission_aggregate_invoice_owner_payments_insurance_liability(self):
        self._agreement(self.owner, "10")
        self._agreement(self.owner2, "5")

        # أ (فرق سعر، مالك 1): شركة 12,000 + ميزان على الشركة 500،
        # صاحب عربية 9,000 + مبيت علينا 300.
        # مستحق المالك 9,800، إجمالي الشركة 12,500، الربح 2,700،
        # احتجاز تأمين 10% = 980.
        wb_a = self.waybill(client_price="12000", owner_price="9000")
        self.add_addition(wb_a["id"], amount="500")
        self.add_addition(
            wb_a["id"],
            kind="OVERNIGHT",
            description="مبيت",
            amount="300",
            bearer="USER",
        )
        # ب (عمولة، مالك 2): شركة = صاحب عربية 10,000، عمولة 10% = 1,000،
        # مستحق المالك 9,000، الربح 1,000، احتجاز 5% = 450.
        wb_b = self.waybill(
            owner=self.owner2.pk,
            vehicle=None,
            driver=None,
            client_price="10000",
            owner_price="10000",
            pricing_mode="COMMISSION",
            commission_rate="10",
        )
        # ج (فرق سعر، مالك 1): شركة 8,000، صاحب عربية 6,500،
        # الربح 1,500، احتجاز 10% = 650.
        wb_c = self.waybill(client_price="8000", owner_price="6500")

        delivered = {wb["id"]: self.deliver(wb["id"]) for wb in (wb_a, wb_b, wb_c)}
        self.assertEqual(delivered[wb_a["id"]]["owner_gross"], "9800.00")
        self.assertEqual(delivered[wb_a["id"]]["grand_total"], "12500.00")
        self.assertEqual(delivered[wb_a["id"]]["profit_amount"], "2700.00")
        self.assertEqual(delivered[wb_a["id"]]["withholding_amount"], "980.00")
        self.assertEqual(delivered[wb_b["id"]]["commission_amount"], "1000.00")
        self.assertEqual(delivered[wb_b["id"]]["owner_gross"], "9000.00")
        self.assertEqual(delivered[wb_b["id"]]["profit_amount"], "1000.00")
        self.assertEqual(delivered[wb_b["id"]]["withholding_amount"], "450.00")
        self.assertEqual(delivered[wb_c["id"]]["owner_gross"], "6500.00")
        self.assertEqual(delivered[wb_c["id"]]["profit_amount"], "1500.00")
        self.assertEqual(delivered[wb_c["id"]]["withholding_amount"], "650.00")

        # عند التسليم وقبل الفوترة: التكلفة مثبتة في 6100، والإيراد غير مفوتر
        # في 4010/1230، ولا التزام تأمين بعد.
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("2000"), Decimal("-25300.00"))
        self.assertEqual(self.gl("4000"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("-30500.00"))
        self.assertEqual(self.gl("1230"), Decimal("30500.00"))
        self.assertEqual(self.gl("6100"), Decimal("25300.00"))
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

        # فاتورة واحدة مجمعة للشركة الشاحنة نفسها رغم اختلاف المالكين:
        # 12,500 + 10,000 + 8,000 = 30,500.
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb_a["id"], wb_b["id"], wb_c["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        self.assertEqual(Decimal(invoice["total"]), Decimal("30500.00"))
        self.assertEqual(
            sum((Decimal(line["line_total"]) for line in invoice["lines"]), Decimal("0")),
            Decimal("30500.00"),
        )
        self.post_invoice(invoice["id"])

        # بعد ترحيل الفاتورة ينعكس الاستحقاق إلى 4000 ولا تتكرر التكلفة.
        self.assertEqual(self.gl("1100"), Decimal("30500.00"))
        self.assertEqual(self.gl("4000"), Decimal("-30500.00"))
        self.assertEqual(self.gl("6100"), Decimal("25300.00"))
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(-self.gl("4000") - self.gl("6100"), Decimal("5200.00"))

        # تحصيل كامل من الشركة الشاحنة.
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.shipper.pk,
                "treasury_account": self.treasury.pk,
                "receipt_date": str(self.today),
                "amount": "30500",
                "allocations_input": [{"invoice": invoice["id"], "amount": "30500"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("1100"), Decimal("0.00"))

        # مالك 1: مستحق 16,300 − تأمين 1,630 − خصم منبع 163 (١٪) = صافي 14,507.
        settlement_1 = self._settle(self.owner, [wb_a["id"], wb_c["id"]])
        self.assertEqual(settlement_1["gross_entitlement"], "16300.00")
        self.assertEqual(settlement_1["withholding_total"], "1630.00")
        self.assertEqual(settlement_1["wht_amount"], "163.00")
        self.assertEqual(settlement_1["net_paid"], "14507.00")
        # مالك 2: مستحق 9,000 − تأمين 450 − خصم منبع 90 (١٪) = صافي 8,460.
        settlement_2 = self._settle(self.owner2, [wb_b["id"]])
        self.assertEqual(settlement_2["gross_entitlement"], "9000.00")
        self.assertEqual(settlement_2["withholding_total"], "450.00")
        self.assertEqual(settlement_2["wht_amount"], "90.00")
        self.assertEqual(settlement_2["net_paid"], "8460.00")

        # لا مستحق متبقٍّ لأصحاب العربيات، واحتجاز التأمين كله التزام قائم.
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.assertEqual(self.gl("2320"), Decimal("-2080.00"))
        settlements = OwnerSettlement.objects.filter(
            pk__in=[settlement_1["id"], settlement_2["id"]],
            status=OwnerSettlement.Status.POSTED,
        )
        self.assertEqual(
            sum((s.withholding_total for s in settlements), Decimal("0")),
            -self.gl("2320"),
        )
        self.assertEqual(
            sum((s.net_paid for s in settlements), Decimal("0")),
            Decimal("22967.00"),
        )

        # النقد المحتفظ به = الربح 5,200 + التزام التأمين 2,080 + التزام
        # خصم المنبع 253 (١٪ على 25,300) — الثلاثة لم تخرج من الخزينة.
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("107533.00"))
        self.assertEqual(self.gl("1000"), Decimal("7533.00"))
        self.assertEqual(
            self.gl("1000"),
            Decimal("5200.00") + Decimal("2080.00") + Decimal("253.00"),
        )

        # كل البوالص مفوترة ومسوّاة، وكل قيد متوازن، وميزان الأستاذ صفر.
        self.assertEqual(
            set(Waybill.objects.filter(pk__in=[wb_a["id"], wb_b["id"], wb_c["id"]]).values_list("status", flat=True)),
            {Waybill.Status.SETTLED},
        )
        lines = list(effective_journal_lines(self.company))
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")),
            sum((line.credit for line in lines), Decimal("0")),
        )
        for entry_id in {line.entry_id for line in lines}:
            entry_lines = [line for line in lines if line.entry_id == entry_id]
            self.assertEqual(
                sum((line.debit for line in entry_lines), Decimal("0")),
                sum((line.credit for line in entry_lines), Decimal("0")),
            )
        self.assertEqual(JournalLine.objects.filter(entry__company=self.company).count(), len(lines))
