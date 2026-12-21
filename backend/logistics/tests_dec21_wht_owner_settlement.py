"""خصم المنبع ١٪ على تسوية صاحب العربية + تفصيل التأمين والادخار + تصفية مطبوعة.

القاعدة (قرار المالك): الوعاء = أجر النقل − عمولة المالك − عمولة الشركة −
التأمين، والادخار لا يُخصم من الوعاء. الترحيل مدين ٢٠٠٠ / دائن ٢١٣٠،
ويظهر سطر صريح في تصفية صاحب العربية. الوعاء صفر أو سالب ⇒ الضريبة صفر.

ملاحظة على التطبيق: البرنامج يحمل عمولة واحدة لكل بوليصة (نفسها ربح
الشركة في وضع العمولة)، ومستحق صاحب العربية يُحسب صافيًا منها، فخصمها
مرة ثانية يخصم المبلغ مرتين — والوعاء يبقى: المستحق بعد العمولة − التأمين.
"""

from decimal import Decimal

from logistics.services import create_owner_settlement, owner_wht_amount
from partners.models import Supplier

from .models import OwnerSettlement

from .tests import LogisticsBase

D = Decimal


class OwnerWithholdingTaxTests(LogisticsBase):
    def _settle(self, withholding_type="INSURANCE", rate="5", **waybill_overrides):
        self.route_price(price="10000")
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": withholding_type,
                "withholding_rate": rate,
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self.waybill(**waybill_overrides)
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_base_is_freight_after_insurance_and_savings_is_not_deducted(self):
        # تأمين ٥٪ من ٩٠٠٠ = ٤٥٠ ⇒ الوعاء ٨٥٥٠ ⇒ الضريبة ٨٥٫٥٠
        settlement = self._settle("INSURANCE")
        self.assertEqual(D(settlement["insurance_total"]), D("450.00"))
        self.assertEqual(D(settlement["savings_total"]), D("0.00"))
        self.assertEqual(D(settlement["wht_base"]), D("8550.00"))
        self.assertEqual(D(settlement["wht_amount"]), D("85.50"))
        self.assertEqual(D(settlement["net_paid"]), D("8464.50"))

    def test_savings_withholding_does_not_shrink_the_base(self):
        # ادخار ٥٪ = ٤٥٠ لكنه لا يُخصم من الوعاء ⇒ ٩٠٠٠ ⇒ الضريبة ٩٠
        settlement = self._settle("SAVINGS")
        self.assertEqual(D(settlement["insurance_total"]), D("0.00"))
        self.assertEqual(D(settlement["savings_total"]), D("450.00"))
        self.assertEqual(D(settlement["wht_base"]), D("9000.00"))
        self.assertEqual(D(settlement["wht_amount"]), D("90.00"))

    def test_commission_is_not_deducted_twice(self):
        # وضع العمولة: سعر ٩٠٠٠ وعمولة ١٠٪ = ٩٠٠ ⇒ المستحق ٨١٠٠ (صافٍ من
        # العمولة أصلًا)، تأمين ٥٪ = ٤٠٥ ⇒ الوعاء ٧٦٩٥ لا ٦٧٩٥.
        settlement = self._settle(
            "INSURANCE",
            client_price="9000",
            owner_price="9000",
            pricing_mode="COMMISSION",
            commission_rate="10",
        )
        self.assertEqual(D(settlement["commission_total"]), D("900.00"))
        self.assertEqual(D(settlement["wht_base"]), D("7695.00"))
        self.assertEqual(D(settlement["wht_amount"]), D("76.95"))

    def test_zero_base_gives_zero_tax(self):
        # احتجاز ١٠٠٪ يستهلك المستحق كله ⇒ الوعاء صفر ⇒ الضريبة صفر.
        settlement = self._settle("INSURANCE", rate="100")
        self.assertEqual(D(settlement["wht_base"]), D("0.00"))
        self.assertEqual(D(settlement["wht_amount"]), D("0.00"))
        self.assertEqual(D(settlement["net_paid"]), D("0.00"))

    def test_negative_base_is_floored_to_zero(self):
        base, amount = owner_wht_amount(gross=D("1000"), insurance=D("1500"))
        self.assertEqual(base, D("0.00"))
        self.assertEqual(amount, D("0.00"))

    def test_rate_is_validated(self):
        with self.assertRaises(ValueError):
            owner_wht_amount(gross=D("1000"), insurance=D("0"), rate=D("150"))

    def test_posting_credits_the_tax_liability_and_reduces_the_payment(self):
        self._settle("INSURANCE")
        # مدين ٢٠٠٠ / دائن ٢١٣٠ بـ٨٥٫٥٠، والرصيد المنقول إلى ٢٣٢٠ ٤٥٠.
        self.assertEqual(self.gl("2130"), D("-85.50"))
        self.assertEqual(self.gl("2320"), D("-450.00"))
        self.assertEqual(self.gl("2000"), D("0.00"))
        settlement = OwnerSettlement.objects.get(owner=Supplier.objects.get(pk=self.owner.pk))
        self.assertEqual(settlement.wht_amount, D("85.50"))
        self.assertEqual(settlement.wht_base, D("8550.00"))

    def test_tax_is_withheld_before_other_deductions(self):
        # المطالبات لا تستهلك مال الضريبة: المتاح بعد الضريبة هو ما يُخصم منه.
        settlement = self._settle("INSURANCE")
        self.assertEqual(D(settlement["wht_amount"]), D("85.50"))
        self.assertEqual(D(settlement["net_paid"]), D("8464.50"))

    def test_settlement_uses_the_service_rate_override(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        owner = Supplier.objects.get(pk=self.owner.pk)
        settlement = create_owner_settlement(
            company=self.company,
            branch=self.branch,
            owner=owner,
            waybill_ids=[wb["id"]],
            settlement_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
            wht_rate=D("2.5"),
        )
        self.assertEqual(settlement.wht_rate, D("2.50"))
        self.assertEqual(settlement.wht_base, D("9000.00"))
        self.assertEqual(settlement.wht_amount, D("225.00"))


class OwnerSettlementSheetTests(OwnerWithholdingTaxTests):
    """التصفية المطبوعة: السطور بالترتيب الذي طلبه المالك."""

    def test_sheet_lists_the_lines_in_order(self):
        settlement = self._settle("INSURANCE")
        resp = self.client.get(f"/api/printing/documents/owner_settlement/{settlement['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        labels = [row["cells"][0] for row in resp.data["rows"]]
        self.assertEqual(labels[0], "أجر النقل")
        self.assertEqual(labels[1], "عمولة الشركة")
        self.assertEqual(labels[2], "التأمين المحتجَز")
        self.assertEqual(labels[3], "الادخار المحتجَز")
        self.assertTrue(labels[4].startswith("خصم المنبع"))
        self.assertIn("1", labels[4])

    def test_sheet_shows_the_tax_amount(self):
        settlement = self._settle("INSURANCE")
        resp = self.client.get(f"/api/printing/documents/owner_settlement/{settlement['id']}/")
        amounts = {row["cells"][0]: row["cells"][1] for row in resp.data["rows"]}
        self.assertIn("85.50", amounts["خصم المنبع 1%"])


class OwnerSettlementSplitColumnsTests(OwnerWithholdingTaxTests):
    def test_api_exposes_insurance_and_savings_separately(self):
        self._settle("SAVINGS")
        settlement = OwnerSettlement.objects.get(owner=Supplier.objects.get(pk=self.owner.pk))
        resp = self.client.get(f"/api/logistics/owner-settlements/{settlement.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(D(resp.data["insurance_total"]), D("0.00"))
        self.assertEqual(D(resp.data["savings_total"]), D("450.00"))
        self.assertEqual(D(resp.data["withholding_total"]), D("450.00"))
        self.assertEqual(D(resp.data["wht_amount"]), D("90.00"))


class OwnerWhtRoundingTests(LogisticsBase):
    def test_amount_is_rounded_to_two_decimals(self):
        base, amount = owner_wht_amount(gross=D("1000.005"), insurance=D("0"))
        self.assertEqual(amount, D("10.00"))
        self.assertEqual(base, D("1000.01"))

    def test_zero_gross_gives_zero(self):
        self.assertEqual(owner_wht_amount(gross=D("0"), insurance=D("0")), (D("0.00"), D("0.00")))
