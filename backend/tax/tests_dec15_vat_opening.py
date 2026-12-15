"""إقرار القيمة المضافة: صافي الإقرار من معادلة واحدة في كل المسارات.

مسار تعديل التسوية من الشاشة كان يحسب الصافي بلا الرصيد الافتتاحي،
فيحفظ 9,000 بدل 14,000 في مثال أحمد (5,000 افتتاحي + 20,000 مخرجات
− 12,000 مدخلات + 1,000 تسوية).
"""

import datetime
from decimal import Decimal

from accounting.services import get_or_create_account, post_journal
from tax.models import VatReturn
from tax.services import create_vat_return, refresh_vat_return, vat_net_payable
from tax.tests import VatReturnTests


class VatAdjustmentUsesOpeningBalanceTests(VatReturnTests):
    def _opening_5000(self):
        post_journal(
            company=self.company,
            entry_date=self.month_start - datetime.timedelta(days=1),
            description="رصيد ضريبة افتتاحي — اختبار",
            lines=[
                {"account": get_or_create_account(self.company, "5990"), "debit": Decimal("5000")},
                {"account": get_or_create_account(self.company, "2100"), "credit": Decimal("5000")},
            ],
            source_type="opening_adjustment",
            check_filed_vat_period=False,
        )

    def test_adjustment_path_adds_the_opening_balance(self):
        self._opening_5000()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.opening_balance, Decimal("5000.00"))
        # أرقام الفترة كما تُحفظ بعد الترحيل: مخرجات 20,000 ومدخلات 12,000.
        VatReturn.objects.filter(pk=vat.pk).update(
            output_tax=Decimal("20000"), input_tax=Decimal("12000"), net_payable=Decimal("13000")
        )
        resp = self.client.patch(
            f"/api/tax/vat-returns/{vat.pk}/",
            {"adjustment": "1000", "adjustment_reason": "تسوية اختبار"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        vat.refresh_from_db()
        # 5,000 + 20,000 − 12,000 + 1,000 = 14,000 لا 9,000.
        self.assertEqual(vat.net_payable, Decimal("14000.00"))
        self.assertEqual(
            Decimal(resp.data["net_payable"]),
            Decimal("14000.00"),
            "الشاشة تعرض نفس الصافي المحفوظ",
        )

    def test_every_path_uses_the_same_equation(self):
        self._opening_5000()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        VatReturn.objects.filter(pk=vat.pk).update(output_tax=Decimal("20000"), input_tax=Decimal("12000"))
        vat.refresh_from_db()
        # المعاينة وإعادة الحساب والتعديل كلها من vat_net_payable.
        self.assertEqual(vat_net_payable(Decimal("20000"), Decimal("12000"), Decimal("5000")), Decimal("13000.00"))
        refreshed = refresh_vat_return(vat)
        # إعادة الحساب من الفواتير (صفر هنا) + الافتتاحي المقفول نفسه.
        self.assertEqual(refreshed.opening_balance, Decimal("5000.00"))
        self.assertEqual(refreshed.net_payable, Decimal("5000.00"))
        self.assertEqual(
            refreshed.net_payable,
            vat_net_payable(refreshed.output_tax, refreshed.input_tax, refreshed.opening_balance, refreshed.adjustment),
        )
