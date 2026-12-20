"""BUG-M064: تقرير تحصيل الشحّانين (أساس الاعتراف) ومطابقة 2120 من الدفتر."""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from retail.models import CustomerReceipt

from .tests import LogisticsBase


class ShipperCollectionsReportTests(LogisticsBase):
    url = "/api/logistics/reports/shipper-collections/"

    def _posted_invoice(self, pickup_days_ago=0, price="10000"):
        self.route_price(price=price)
        waybill = self.waybill(pickup_date=str(self.today - datetime.timedelta(days=pickup_days_ago)))
        self.deliver(waybill["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/", {"waybill_ids": [waybill["id"]]}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        return waybill, resp.data

    def _claim_with_entry(self, amount="1000", claim_date=None, entry_date=None):
        from logistics.models import OwnerClaim

        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            amount=Decimal(amount),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            destination=OwnerClaim.Destination.SHIPPER,
            claim_date=claim_date or self.today,
            status=OwnerClaim.Status.APPROVED,
        )
        entry = post_journal(
            company=self.company,
            entry_date=entry_date or self.today,
            description="مطالبة مستحقة للشركة المشحون عنها",
            lines=[
                {"account": get_account(self.company, "4200"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "2120"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            branch=self.branch,
            source_type="owner_claim",
            source_id=str(claim.pk),
        )
        claim.journal_entry = entry
        claim.save(update_fields=["journal_entry"])
        return claim

    def _settlement_with_entry(self, claim, amount="1000"):
        from logistics.models import OwnerClaimSettlement

        settlement = OwnerClaimSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            claim=claim,
            owner=self.owner,
            method=OwnerClaimSettlement.Method.DISCOUNT,
            amount=Decimal(amount),
            settlement_date=self.today,
            status=OwnerClaimSettlement.Status.POSTED,
        )
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="تسوية مطالبة بخصم على فاتورة",
            lines=[
                {"account": get_account(self.company, "2120"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            branch=self.branch,
            source_type="owner_claim_settlement",
            source_id=str(settlement.pk),
        )
        settlement.journal_entry = entry
        settlement.save(update_fields=["journal_entry"])
        return settlement

    def _report(self, **params):
        params.setdefault("date_from", str(self.today))
        params.setdefault("date_to", str(self.today))
        resp = self.client.get(self.url, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_period_follows_the_recognition_date_not_the_pickup_date(self):
        """بوليصة تحميلها قديم وفاتورتها النهاردة: تظهر في فترة الاعتراف لا التحميل."""
        self._posted_invoice(pickup_days_ago=10)
        old = self.client.get(
            self.url,
            {
                "date_from": str(self.today - datetime.timedelta(days=20)),
                "date_to": str(self.today - datetime.timedelta(days=15)),
            },
        )
        self.assertEqual(old.status_code, 200, old.content)
        self.assertEqual(Decimal(old.data["totals"]["billed"]), Decimal("0.00"))
        self.assertEqual(old.data["shippers"], [])

        today = self._report()
        self.assertEqual(today["basis"], "recognition_date")
        self.assertEqual(Decimal(today["totals"]["billed"]), Decimal("10000.00"))
        self.assertEqual(today["shippers"][0]["shipper_id"], self.shipper.pk)

    def test_collections_remaining_and_aging_are_the_as_of_open_balance(self):
        """«متبقٍ» والأعمار رصيد كما في التاريخ، لا متبقي فواتير الفترة."""
        self._posted_invoice()
        CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.shipper,
            treasury_account=self.treasury,
            number="RC-9001",
            receipt_date=self.today,
            amount=Decimal("4000"),
        )
        row = self._report()["shippers"][0]
        self.assertEqual(Decimal(row["billed"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["collected"]), Decimal("4000.00"))
        self.assertEqual(Decimal(row["remaining"]), Decimal("6000.00"))
        self.assertEqual(Decimal(row["aging"]["total"]), Decimal("6000.00"))

    def test_a_shipper_with_only_pre_period_invoices_still_shows_his_open_balance(self):
        """شحّان فواتيره كلها قبل الفترة ورصيده لسه مفتوح: يظهر بمتبقٍ، والإجمالي يشمله.

        كان الجدول يُبنى من فواتير الفترة وحدها، فسقط الشحّان من الجدول ومن
        إجمالي «متبقٍ» معًا — فيعرض التقرير رصيدًا أقل من الحقيقة.
        """
        self._posted_invoice()  # فاتورة معترف بها النهاردة برصيد 10,000
        tomorrow = str(self.today + datetime.timedelta(days=1))
        report = self._report(date_from=tomorrow, date_to=tomorrow)
        self.assertEqual(Decimal(report["totals"]["billed"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["totals"]["collected"]), Decimal("0.00"))
        row = next((r for r in report["shippers"] if r["shipper_id"] == self.shipper.pk), None)
        self.assertIsNotNone(row, "شحّان له رصيد مفتوح سقط من الجدول")
        self.assertEqual(Decimal(row["billed"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["remaining"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["aging"]["total"]), Decimal("10000.00"))
        self.assertEqual(Decimal(report["totals"]["remaining"]), Decimal("10000.00"))

    def test_2120_closing_equals_opening_plus_movement_and_ties_to_trial_balance(self):
        claim = self._claim_with_entry()
        self._settlement_with_entry(claim)
        section = self._report()["claim_liability_2120"]
        self.assertEqual(Decimal(section["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(section["totals"]["debit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(section["totals"]["credit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(section["closing_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(section["movement"]), Decimal("0.00"))
        self.assertTrue(section["ties"])
        self.assertEqual(Decimal(section["trial_balance"]), Decimal(section["closing_balance"]))

    def test_every_2120_line_traces_to_its_document_and_counter_line(self):
        claim = self._claim_with_entry()
        self._settlement_with_entry(claim)
        section = self._report()["claim_liability_2120"]
        self.assertEqual(len(section["lines"]), 2)
        claim_line = next(line for line in section["lines"] if line["document_type"] == "claim")
        self.assertEqual(claim_line["source_type"], "owner_claim")
        self.assertEqual(claim_line["document_number"], f"CLAIM-{claim.pk}")
        self.assertEqual(Decimal(claim_line["credit"]), Decimal("1000.00"))
        self.assertIn("4200", claim_line["counter_accounts"])
        self.assertEqual(claim_line["owner_id"], self.owner.pk)
        self.assertTrue(claim_line["assigned"])
        settlement_line = next(line for line in section["lines"] if line["document_type"] == "settlement")
        self.assertIn("1100", settlement_line["counter_accounts"])
        self.assertEqual(Decimal(settlement_line["debit"]), Decimal("1000.00"))

    def test_unassigned_movement_is_named_and_detail_plus_unassigned_equals_total(self):
        claim = self._claim_with_entry()
        self._settlement_with_entry(claim)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="التزام إضافي على 2120 بلا مستند مطالبة",
            lines=[
                {"account": get_account(self.company, "6100"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2120"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.admin,
            branch=self.branch,
        )
        section = self._report()["claim_liability_2120"]
        self.assertEqual(Decimal(section["unassigned"]["amount"]), Decimal("500.00"))
        self.assertEqual(section["unassigned"]["lines"], 1)
        owners_total = sum((Decimal(owner["net_2120"]) for owner in section["owners"]), Decimal("0"))
        self.assertEqual(owners_total + Decimal(section["unassigned"]["amount"]), Decimal(section["movement"]))
        self.assertEqual(Decimal(section["closing_balance"]), Decimal("500.00"))
        self.assertTrue(section["ties"])
        self.assertIn("غير مُخصَّص (500.00)", self._report()["header"])

    def test_distribution_and_identity_cover_the_opening_balance_not_only_the_period(self):
        """افتتاحي 50,000 + حركة 3,000 ⇒ الختامي 53,000، والهوية على الختامي لا على الحركة."""
        self._claim_with_entry(
            amount="50000",
            claim_date=self.today - datetime.timedelta(days=100),
            entry_date=self.today - datetime.timedelta(days=100),
        )
        self._claim_with_entry(amount="2000")
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="التزام إضافي على 2120 بلا مستند",
            lines=[
                {"account": get_account(self.company, "6100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2120"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            created_by=self.admin,
            branch=self.branch,
        )
        section = self._report()["claim_liability_2120"]
        self.assertEqual(Decimal(section["opening_balance"]), Decimal("50000.00"))
        self.assertEqual(Decimal(section["movement"]), Decimal("3000.00"))
        self.assertEqual(Decimal(section["closing_balance"]), Decimal("53000.00"))
        self.assertEqual(
            Decimal(section["owners_total"]) + Decimal(section["unassigned"]["amount"]), Decimal("53000.00")
        )
        self.assertIn("= رصيد الحساب (53000.00)", self._report()["header"])

    def test_a_claim_from_before_the_period_still_appears_in_over_90(self):
        """مطالبة قبل الفترة بظهور في +90، مش تختفي لأنها بره سطور الفترة."""
        self._claim_with_entry(
            amount="7000",
            claim_date=self.today - datetime.timedelta(days=200),
            entry_date=self.today - datetime.timedelta(days=200),
        )
        section = self._report()["claim_liability_2120"]
        self.assertEqual(section["totals"]["credit"], "0.00")
        self.assertEqual(Decimal(section["closing_balance"]), Decimal("7000.00"))
        owner = section["owners"][0]
        self.assertEqual(Decimal(owner["aging"]["over_90"]), Decimal("7000.00"))

    def test_lines_table_totals_match_the_period_totals(self):
        """مجموع مدين/دائن من جدول السطور = totals للفترة بالقرش — الجدول فترة مش كل التاريخ."""
        self._claim_with_entry(
            amount="50000",
            claim_date=self.today - datetime.timedelta(days=100),
            entry_date=self.today - datetime.timedelta(days=100),
        )
        self._claim_with_entry(amount="2000")
        self._settlement_with_entry(self._claim_with_entry(amount="1500"))
        section = self._report()["claim_liability_2120"]
        table_debit = sum((Decimal(line["debit"]) for line in section["lines"]), Decimal("0"))
        table_credit = sum((Decimal(line["credit"]) for line in section["lines"]), Decimal("0"))
        self.assertEqual(table_debit, Decimal(section["totals"]["debit"]))
        self.assertEqual(table_credit, Decimal(section["totals"]["credit"]))
        # الافتتاحي بره الجدول وبره الإجماليات، لكنه داخل الختامي والتوزيع.
        self.assertEqual(Decimal(section["opening_balance"]), Decimal("50000.00"))
        self.assertEqual(Decimal(section["closing_balance"]), Decimal("52500.00"))
        self.assertEqual(len(section["lines"]), 3)

    def test_aging_puts_an_old_claim_in_the_over_90_bucket(self):
        self._claim_with_entry(claim_date=self.today - datetime.timedelta(days=200))
        section = self._report()["claim_liability_2120"]
        owner = section["owners"][0]
        self.assertEqual(Decimal(owner["net_2120"]), Decimal("1000.00"))
        self.assertEqual(Decimal(owner["aging"]["over_90"]), Decimal("1000.00"))
        self.assertEqual(Decimal(owner["aging"]["current"]), Decimal("0.00"))
