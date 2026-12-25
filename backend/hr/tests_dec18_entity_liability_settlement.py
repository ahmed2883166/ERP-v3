"""تأمينات #1 (١٨ ديسمبر): سداد مستحق الجهة كمستند مستقل بسقف.

قبل الإصلاح: لا مسار لسداد 2110/2210 — التسويات تسدّد صافي الموظفين (2200)
وحده، وسداد الجهة كان حركة خزينة عامة بلا سقف ولا ربط بالحساب.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.services import get_account, post_journal
from core.clock import today as clock_today
from hr.models import PayrollLiabilitySettlement
from hr.services import payroll_entity_dues, reverse_liability_settlement, settle_entity_liability
from hr.tests import HrTestBase

TODAY = datetime.date.today()
EARLIER = TODAY.replace(day=1)


class EntityLiabilitySettlementTests(HrTestBase):
    def setUp(self):
        super().setUp()
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=EARLIER,
            description="تمويل",
        )
        # التزام جهة قائم في الماضي: 2110 = 1,000 و2210 = 2,000.
        post_journal(
            company=self.company,
            entry_date=EARLIER,
            description="استحقاق ضريبة وتأمينات",
            lines=[
                {"account": get_account(self.company, "6200"), "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2110"), "debit": Decimal("0"), "credit": Decimal("1000")},
                {"account": get_account(self.company, "2210"), "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            created_by=self.user,
        )

    def test_dues_show_tax_and_insurance_separately(self):
        dues = payroll_entity_dues(self.company)
        self.assertEqual(Decimal(dues["tax"]["due"]), Decimal("1000"))
        self.assertEqual(Decimal(dues["insurance"]["due"]), Decimal("2000"))
        self.assertEqual(dues["tax"]["account_code"], "2110")
        self.assertEqual(dues["insurance"]["account_code"], "2210")

    def test_pay_insurance_within_cap_posts_to_2210(self):
        settlement = settle_entity_liability(
            company=self.company,
            treasury_account=self.cash,
            liability="insurance",
            amount=Decimal("2000"),
            settlement_date=TODAY,
            created_by=self.user,
        )
        self.assertEqual(settlement.liability_account, get_account(self.company, "2210"))
        self.assertEqual(settlement.cycle, None)
        dues_after = payroll_entity_dues(self.company)
        self.assertEqual(Decimal(dues_after["insurance"]["due"]), Decimal("0"))
        # الضريبة لم تُمسّ.
        self.assertEqual(Decimal(dues_after["tax"]["due"]), Decimal("1000"))

    def test_overpayment_refused(self):
        with self.assertRaisesMessage(ValidationError, "يتجاوز مستحق"):
            settle_entity_liability(
                company=self.company,
                treasury_account=self.cash,
                liability="tax",
                amount=Decimal("1100"),
                settlement_date=TODAY,
                created_by=self.user,
            )
        self.assertEqual(PayrollLiabilitySettlement.objects.filter(cycle__isnull=True).count(), 0)

    def test_future_settlement_date_refused(self):
        # «مستقبلي» يُقاس على ساعة التست (TEST_TODAY) لا على اليوم الحقيقي:
        # كان TODAY+3 وهو ماضٍ بالنسبة لساعة الاختبار فلا يُرفض.
        with self.assertRaisesMessage(ValidationError, "مستقبلي"):
            settle_entity_liability(
                company=self.company,
                treasury_account=self.cash,
                liability="tax",
                amount=Decimal("500"),
                settlement_date=clock_today() + datetime.timedelta(days=3),
                created_by=self.user,
            )

    def test_reverse_entity_settlement_restores_same_account(self):
        settlement = settle_entity_liability(
            company=self.company,
            treasury_account=self.cash,
            liability="insurance",
            amount=Decimal("2000"),
            settlement_date=TODAY,
            created_by=self.user,
        )
        self.assertEqual(Decimal(payroll_entity_dues(self.company)["insurance"]["due"]), Decimal("0"))
        reverse_liability_settlement(settlement.pk, actor=self.user)
        # العكس يعود على 2210 لا على 2200: الالتزام يرجع كاملًا.
        self.assertEqual(Decimal(payroll_entity_dues(self.company)["insurance"]["due"]), Decimal("2000"))
        self.assertEqual(Decimal(payroll_entity_dues(self.company)["tax"]["due"]), Decimal("1000"))
