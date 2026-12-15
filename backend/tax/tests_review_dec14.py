"""مراجعة 14/12/2026 — تسوية إقرار القيمة المضافة بلا رصيد كافٍ في 2100.

الثغرة: settle_vat_return كان يتحقق من الحالة والتاريخ وصفر الصافي فقط،
لا من رصيد 2100. إقرار مُقدَّم استُهلك رصيده بقيد آخر كان يُسدَّد نقدًا
(أو يُسترد) بلا مستحق يقابله. الآن: التسوية ترفض إن كان الرصيد المتاح
أقل من المبلغ، وتقول المتاح والمطلوب.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, get_or_create_account, post_journal
from tax import tests as tax_tests
from tax.services import create_vat_return, settle_vat_return, submit_vat_return
from treasury.models import TreasuryAccount


class VatSettlementBalanceGuardTests(TestCase):
    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _submitted(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        return vat

    def test_refund_beyond_available_balance_is_refused(self):
        vat = self._submitted()
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        # استهلاك رصيد 2100 بقيد آخر (تحويل ضريبة المدخلات إلى مصروف):
        # بعد التقديم يبقى الرصيد صفرًا والاسترداد بلا مستحق.
        post_journal(
            company=self.company,
            entry_date=self.month_end,
            description="استهلاك رصيد الضريبة — اختبار حارس التسوية",
            lines=[
                {
                    "account": get_or_create_account(self.company, "5990"),
                    "debit": Decimal("140"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "2100"),
                    "debit": Decimal("0"),
                    "credit": Decimal("140"),
                },
            ],
            check_filed_vat_period=False,
        )
        with self.assertRaises(ValueError) as refused:
            settle_vat_return(
                vat,
                treasury_account=self.bank,
                settlement_date=self.month_end,
                user=self.user,
                allow_credit_refund=True,
            )
        message = str(refused.exception)
        self.assertIn("لا يغطي", message)
        self.assertIn("140", message)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
