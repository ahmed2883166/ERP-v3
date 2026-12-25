"""تقرير أعمار أصحاب العربيات: العقد، الصفوف الصفرية، الإجماليات، آخر حركة."""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from logistics.models import OwnerClaim, OwnerClaimSettlement, OwnerProfile
from logistics.services import OWNERS_AGING_BUCKET_KEYS, OWNERS_AGING_MONEY_KEYS, owners_aging_report
from partners.models import Supplier

from .tests import LogisticsBase

ROW_CONTRACT = {
    "owner_id",
    "owner_name",
    "balance",
    "state",
    "state_note",
    "aging",
    "overdue",
    "insurance",
    "claims",
    "custody",
    "advances",
    "last_movement",
}


class OwnersAgingTests(LogisticsBase):
    def _settlement(self, owner, amount, day):
        """تسوية صاحب عربية على مطالبة معتمدة — المصدر اللي بيربط 2120 بصاحبه."""
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal(str(amount)),
            reason="مطالبة اختبار",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=day,
            status=OwnerClaim.Status.APPROVED,
        )
        return OwnerClaimSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            claim=claim,
            owner=owner,
            amount=Decimal(str(amount)),
            method=OwnerClaimSettlement.Method.DISCOUNT,
            settlement_date=day,
            status=OwnerClaimSettlement.Status.POSTED,
        )

    def setUp(self):
        super().setUp()
        self.report = owners_aging_report(self.company, date_to=self.today)

    def _row(self, owner_id):
        return next(row for row in self.report["rows"] if row["owner_id"] == owner_id)

    def test_owner_without_movement_appears_with_zero_row(self):
        # صاحب عربية بلا أي مستند: صف أصفار ظاهر لا صف مختفي.
        owner = Supplier.objects.create(company=self.company, name="صاحب بلا حركة")
        OwnerProfile.objects.create(company=self.company, owner=owner)
        report = owners_aging_report(self.company, date_to=self.today)
        row = next(row for row in report["rows"] if row["owner_id"] == owner.pk)
        for key in OWNERS_AGING_MONEY_KEYS:
            self.assertEqual(Decimal(row[key]), Decimal("0.00"), key)
        for key in OWNERS_AGING_BUCKET_KEYS:
            self.assertEqual(Decimal(row["aging"][key]), Decimal("0.00"), key)
        self.assertEqual(row["state"], "settled")
        self.assertIsNone(row["last_movement"])

    def test_row_contract_matches_screen_contract(self):
        # عقد الصف مطابق لعقد الشاشة: كل صف بنفس المفاتيح ونفس مفاتيح الشرائح.
        self.assertTrue(self.report["rows"])
        for row in self.report["rows"]:
            self.assertEqual(set(row), ROW_CONTRACT)
            self.assertEqual(set(row["aging"]), set(OWNERS_AGING_BUCKET_KEYS))
        self.assertEqual(
            set(self.report["totals"]),
            set(OWNERS_AGING_MONEY_KEYS) | {"aging", "owners", "debit_owners", "credit_owners"},
        )
        self.assertEqual(set(self.report["totals"]["aging"]), set(OWNERS_AGING_BUCKET_KEYS))

    def test_totals_equal_sum_of_rows(self):
        rows = self.report["rows"]
        for key in OWNERS_AGING_MONEY_KEYS:
            expected = sum((Decimal(row[key]) for row in rows), Decimal("0"))
            self.assertEqual(Decimal(self.report["totals"][key]), expected, key)
        for key in OWNERS_AGING_BUCKET_KEYS:
            expected = sum((Decimal(row["aging"][key]) for row in rows), Decimal("0"))
            self.assertEqual(Decimal(self.report["totals"]["aging"][key]), expected, key)
        self.assertEqual(self.report["totals"]["owners"], len(rows))

    def test_debit_owner_shows_state_and_note(self):
        # سداد بلا مطالبة مقابلة: 2120 مدين ⇒ حالة «مدين» وملاحظة صريحة.
        owner = Supplier.objects.get(pk=self.owner.pk)
        settlement = self._settlement(owner, "500", self.today)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="سداد صاحب عربية",
            lines=[
                {"account": get_account(self.company, "2120"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            source_type="owner_claim_settlement",
            source_id=str(settlement.pk),
        )
        report = owners_aging_report(self.company, date_to=self.today)
        row = next(r for r in report["rows"] if r["owner_id"] == owner.pk)
        self.assertEqual(Decimal(row["balance"]), Decimal("-500.00"))
        self.assertEqual(row["state"], "debit")
        self.assertTrue(row["state_note"])

    def test_last_movement_is_newest_journal_line(self):
        owner = Supplier.objects.get(pk=self.owner.pk)
        older_day = self.today - datetime.timedelta(days=10)
        older = self._settlement(owner, "100", older_day)
        newer = self._settlement(owner, "200", self.today)
        for settlement, day in ((older, older_day), (newer, self.today)):
            post_journal(
                company=self.company,
                entry_date=day,
                description="سداد صاحب عربية",
                lines=[
                    {"account": get_account(self.company, "2120"), "debit": settlement.amount, "credit": Decimal("0")},
                    {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": settlement.amount},
                ],
                source_type="owner_claim_settlement",
                source_id=str(settlement.pk),
            )
        report = owners_aging_report(self.company, date_to=self.today)
        row = next(r for r in report["rows"] if r["owner_id"] == owner.pk)
        self.assertIsNotNone(row["last_movement"])
        self.assertEqual(row["last_movement"]["date"], str(self.today))
        self.assertTrue(row["last_movement"]["entry_number"])
