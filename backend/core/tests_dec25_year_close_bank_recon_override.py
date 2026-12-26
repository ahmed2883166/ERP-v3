"""إقفال سنة وحساب بنك بلا مطابقة كشف: مانع + تجاوز صريح مُسجَّل.

الحارس نفسه صح (بعد الإقفال لا تُرحَّل قيود تسوية الفرق)، لكن عميلًا بلا
مطابقة متاحة كان يتقفل عليه الباب بلا مخرج. الآن: تأكيد صريح يُسجَّل في
سجل التدقيق بنفس نمط «مخصص الإجازات غير المرحَّل».
"""

import datetime
from decimal import Decimal

from accounting.closing import close_fiscal_year, pre_close_check
from accounting.services import seed_default_chart
from accounting.services import get_or_create_account, post_journal
from audit.models import AuditLog
from core.services import create_company_with_setup, create_fiscal_year
from django.test import TestCase
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening

D = Decimal


class YearCloseBankReconOverrideTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة إقفال")
        # دليل الحسابات الافتراضي: create_company_with_setup لا يبذره،
        # فـ1010/6300 غير موجودين ويقع التجهيز.
        seed_default_chart(cls.company)
        # سنة مالية **منتهية** (٢٠٢٥): إقفال السنة الجارية مرفوض بحق
        # («لا تُقفل سنة جارية»)، فالتست يحتاج سنة انتهت فعلًا.
        cls.fy = create_fiscal_year(cls.company, 2025)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_or_create_account(cls.company, "1010"),
            current_balance=D("0"),
            opening_balance=D("10000"),
        )
        post_treasury_opening(cls.bank, entry_date=cls.fy.start_date)
        # نشاط بسيط داخل السنة حتى يوجد ما يُقفل.
        post_journal(
            company=cls.company,
            entry_date=cls.fy.start_date + datetime.timedelta(days=10),
            description="مصروف إيجار",
            lines=[
                {"account": get_or_create_account(cls.company, "6300"), "debit": D("1000"), "credit": D("0")},
                # من البنك لا من الصندوق: الصندوق بلا رصيد فيقع تحذير
                # الخزينة السالبة. البنك هو موضوع التست أصلًا.
                {"account": get_or_create_account(cls.company, "1010"), "debit": D("0"), "credit": D("1000")},
            ],
            source_type="manual",
            source_id="1",
        )

    def _kinds(self):
        return [b["kind"] for b in pre_close_check(self.company, self.fy)]

    def test_bank_without_reconciliation_blocks_by_default(self):
        self.assertIn("bank_reconciliation", self._kinds())

    def test_explicit_confirmation_clears_the_blocker_and_is_audited(self):
        self.assertNotIn(
            "bank_reconciliation",
            [
                b["kind"]
                for b in pre_close_check(self.company, self.fy, confirmed_bank_reconciliation_unreconciled=True)
            ],
        )
        close_fiscal_year(
            self.company,
            self.fy,
            confirm_bank_reconciliation_unreconciled=True,
        )
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company,
                action="confirm_bank_reconciliation_unreconciled",
                object_id=str(self.fy.pk),
            ).exists()
        )
