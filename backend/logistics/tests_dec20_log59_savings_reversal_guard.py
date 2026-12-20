"""بند ٥٩: حارس عكس تسوية الادخار كان يقارن الإجمالي برصيد التأمين وحده.

عكس التسوية يزيل احتجازها من 2320/2321. الحارس القديم:
`insurance_balance(owner, company) - settlement.withholding_total` — أي إجمالي
احتجاز التسوية (تأمين + ادخار) مقابل رصيد **التأمين** فقط:
- تسوية ادخار صُرف رصيدها تمرّ لأن رصيد التأمين سليم، فيصبح 2321 مدينًا.
- تسوية ادخار لم يُصرف منها شيء تُرفض بلا سبب لأن رصيد التأمين صفر.
الفحص الآن لكل نوع على رصيده هو.
"""

from decimal import Decimal

from partners.models import Supplier

from .models import InsuranceRelease, OwnerSettlement
from .services import release_insurance, reverse_owner_settlement

from .tests import LogisticsBase


class SavingsSettlementReversalGuardTests(LogisticsBase):
    def _settle_with(self, withholding_type):
        self.route_price(price="10000")
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": withholding_type,
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self.waybill()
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

    def _insurance_balance_of(self, amount):
        # تسوية قديمة بلا سطور تُحسب تأمينًا (كما في insurance_balance).
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=Supplier.objects.get(pk=self.owner.pk),
            settlement_date=self.today,
            withholding_total=Decimal(amount),
            status=OwnerSettlement.Status.POSTED,
        )

    def _release(self, amount, kind):
        return release_insurance(
            company=self.company,
            branch=self.branch,
            owner=Supplier.objects.get(pk=self.owner.pk),
            amount=Decimal(amount),
            release_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
            kind=kind,
        )

    def test_reversing_savings_settlement_after_savings_payout_is_refused(self):
        # رصيد تأمين قائم يجعل الحارس القديم يمرّر العكس (2000 − 450 > 0).
        self._insurance_balance_of("2000")
        settlement = self._settle_with("SAVINGS")
        self.assertEqual(self.gl("2321"), Decimal("-450.00"))
        self._release("450", InsuranceRelease.Kind.SAVINGS)
        self.assertEqual(self.gl("2321"), Decimal("0.00"))

        with self.assertRaisesMessage(ValueError, "الادخار"):
            reverse_owner_settlement(settlement["id"], company=self.company, actor=self.admin)

        self.assertEqual(OwnerSettlement.objects.get(pk=settlement["id"]).status, OwnerSettlement.Status.POSTED)
        # 2321 لم يتحرك: العكس لم يُرحَّل أصلًا.
        self.assertEqual(self.gl("2321"), Decimal("0.00"))

    def test_reversing_savings_settlement_without_payout_works(self):
        settlement = self._settle_with("SAVINGS")
        self.assertEqual(self.gl("2321"), Decimal("-450.00"))

        reversed_settlement = reverse_owner_settlement(settlement["id"], company=self.company, actor=self.admin)

        self.assertEqual(reversed_settlement.status, OwnerSettlement.Status.REVERSED)
        self.assertEqual(self.gl("2321"), Decimal("0.00"))

    def test_reversing_insurance_settlement_after_insurance_payout_is_still_refused(self):
        settlement = self._settle_with("INSURANCE")
        self._release("450", InsuranceRelease.Kind.INSURANCE)

        with self.assertRaisesMessage(ValueError, "التأمين"):
            reverse_owner_settlement(settlement["id"], company=self.company, actor=self.admin)
