"""بند ٥ من تقرير الضرائب: حارس ترتيب التقديم كان يرى فواتير البيع/الشراء فقط.

العيب: `_earlier_unfiled_vat_month` كان يفحص SalesInvoice/SalesReturn/
PurchaseInvoice/PurchaseReturn، فأي ضريبة على 2100 من مصدر آخر (مطعم،
مقاولات، طبية، استيراد، قيد يدوي) لا تُرى، ويُقدَّم إقرار الشهر التالي
تراكميًا بينما الشهر السابق بلا أرقام ولا تسوية.

القاعدة بعد الإصلاح: الفحص على حركة 2100 في الدفتر لكل شهر قبل الفترة —
كل زيادة دائنة بلا إقرار مقدَّم لشهرها تمنع التقديم، والقيود النظامية
(تسوية، إقفال، افتتاحي، إعادة تقييم) مستبعدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from tax.services import create_vat_return, submit_vat_return

JAN = (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
FEB = (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
MAR = (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))


class EarlierUnfiledVatMonthTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: بيانات يناير ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )

    def _vat_credit(self, amount, day, source_type):
        post_journal(
            company=self.company,
            entry_date=day,
            description="ضريبة مستحقة",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
            source_type=source_type,
        )

    def test_manual_vat_movement_in_earlier_month_blocks_submission(self):
        # ضريبة من مصدر غير فواتير البيع/الشراء (قيد يدوي / مطعم / مقاولات).
        self._vat_credit(Decimal("140"), datetime.date(2026, 1, 20), "manual_adjustment")
        feb = create_vat_return(self.company, *FEB, user=self.user)
        with self.assertRaisesMessage(ValueError, "قدّم إقرار 2026-01 الأول"):
            submit_vat_return(feb, user=self.user)

    def test_manual_opening_balance_before_first_filing_does_not_block(self):
        """شركة بتبدأ بقيد افتتاحي يدوي على 2100 (بلا مصدر) — أول تقديم يمرّ."""
        self._vat_credit(Decimal("140"), datetime.date(2026, 1, 20), "")
        feb = create_vat_return(self.company, *FEB, user=self.user)
        submitted = submit_vat_return(feb, user=self.user)
        self.assertEqual(submitted.status, "SUBMITTED")

    def test_manual_entry_after_first_filing_still_blocks(self):
        """بعد أول إقرار، القيد اليدوي في شهر بلا إقرار يبقى شهرًا غير معلن."""
        from tax.models import VatReturn

        VatReturn.objects.create(
            company=self.company,
            period_start=JAN[0],
            period_end=JAN[1],
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("0"),
            created_by=self.user,
        )
        # بعد تقديم يناير لا يُرحَّل فيه قيد (حارس الفترة المقدَّمة)، فالقيد
        # اليدوي يقع في فبراير غير المقدَّم — ويجب أن يمنع تقديم مارس.
        self._vat_credit(Decimal("140"), datetime.date(2026, 2, 10), "")
        mar = create_vat_return(self.company, *MAR, user=self.user)
        with self.assertRaisesMessage(ValueError, "قدّم إقرار 2026-02 الأول"):
            submit_vat_return(mar, user=self.user)

    def test_exempt_system_entries_do_not_block_submission(self):
        # قيد تسوية/إقفال لا يمثل ضريبة نشاط غير معلنة.
        self._vat_credit(Decimal("140"), datetime.date(2026, 1, 20), "vat_settlement")
        feb = create_vat_return(self.company, *FEB, user=self.user)
        submitted = submit_vat_return(feb, user=self.user)
        self.assertEqual(submitted.status, "SUBMITTED")

    def test_payment_only_month_does_not_block_submission(self):
        # شهر فيه سداد فقط (مدين 2100) ليس شهر ضريبة غير معلنة.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 10),
            description="سداد إقرار سابق",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.user,
            source_type="vat_settlement",
        )
        feb = create_vat_return(self.company, *FEB, user=self.user)
        submitted = submit_vat_return(feb, user=self.user)
        self.assertEqual(submitted.status, "SUBMITTED")
