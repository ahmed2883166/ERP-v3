"""T-01 (عالي): صرف/خصم تأمين بتاريخ سابق لتمويله.

كان الرصيد يُقرأ «اليوم» لا بتاريخ الصرف/المطالبة، فصرف بتاريخ أقدم من
التسوية التي كوّنت الرصيد يمر ويقلب 2320 مدينًا في سنة سابقة (وتُقفل
عليها) بدل أن يُخصم من رصيد لاحق.
"""

import datetime
from decimal import Decimal

from partners.models import Supplier

from .models import OwnerClaim, OwnerSettlement
from .services import approve_claim, insurance_balance, release_insurance

from .tests import LogisticsBase


class BackdatedInsuranceTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.owner_obj = Supplier.objects.get(pk=self.owner.pk)
        self.settlement_day = self.today - datetime.timedelta(days=5)
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            settlement_date=self.settlement_day,
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )

    def test_release_before_the_settlement_is_refused(self):
        before = self.settlement_day - datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "رصيد"):
            release_insurance(
                company=self.company,
                branch=self.branch,
                owner=self.owner_obj,
                amount=Decimal("300"),
                release_date=before,
                treasury_account=self.treasury,
                actor=self.admin,
            )
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("1000.00"))

    def test_release_on_or_after_the_settlement_is_allowed(self):
        release_insurance(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            amount=Decimal("300"),
            release_date=self.settlement_day,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("700.00"))

    def test_claim_before_the_settlement_applies_nothing(self):
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            amount=Decimal("500"),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.INSURANCE,
            destination=OwnerClaim.Destination.USER,
            claim_date=self.settlement_day - datetime.timedelta(days=10),
            status=OwnerClaim.Status.DRAFT,
            created_by=self.accountant,
        )
        approved = approve_claim(claim.pk, company=self.company, actor=self.admin)
        # لا رصيد في تاريخ المطالبة: لا خصم من التأمين، وتُسجَّل مطالبة تسوية.
        self.assertEqual(approved.amount_applied, Decimal("0.00"))
        self.assertIsNone(approved.journal_entry_id)
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("1000.00"))
