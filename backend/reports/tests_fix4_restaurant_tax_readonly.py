"""مطاعم 11 (دفعة 4): تقرير ضريبة المطعم قراءة بلا كتابة.

``_restaurant_tax_totals`` كان يستدعي ``get_or_create_account``
لـ2100 و4000 أثناء قراءة التقرير، ففتح تقرير ضريبة لشركة بلا
الحسابين يزرعهما في شجرتها. الغائب يعني لا قيود عليه أصلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import seed_default_chart
from core.test_support import open_rollover_periods
from core.services import create_company_with_setup
from reports.services import _restaurant_tax_totals


class RestaurantTaxReadOnlyTests(TestCase):
    def test_missing_accounts_are_not_created_by_reading(self):
        company = create_company_with_setup(name="شركة مطعم بلا حسابي الضريبة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        # الهجرة accounting/0041 تربط 2100/2130 في إعدادات المحاسبة بـPROTECT،
        # فحذف الحساب مستحيل وهو مربوط. شركة قديمة بلا الحسابين تكون بلا ربط
        # أيضًا — نفكّ الربط، ونرجّعه في finally حتى لا يتأثر ما بعد هذا التست.
        settings_row = AccountingSettings.objects.get(company=company)
        settings_row.input_vat_account = None
        settings_row.withholding_tax_account = None
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])
        try:
            # حذف الحسابين كما في شركة قديمة لم يُزرعا فيها (لا قيود عليهما).
            ChartOfAccount.objects.filter(company=company, code__in=("2100", "4000")).delete()
            self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2100").exists())

            result = _restaurant_tax_totals(company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))

            self.assertEqual(result["count"], 0)
            self.assertEqual(result["tax"], Decimal("0"))
            self.assertEqual(result["subtotal"], Decimal("0"))
            # القراءة لم تكتب: الحسابان ما زالا غائبين بعد التقرير.
            self.assertFalse(ChartOfAccount.objects.filter(company=company, code__in=("2100", "4000")).exists())
        finally:
            vat = ChartOfAccount.objects.filter(company=company, code="2100").first()
            wht = ChartOfAccount.objects.filter(company=company, code="2130").first()
            AccountingSettings.objects.filter(pk=settings_row.pk).update(
                input_vat_account_id=vat.pk if vat else None,
                withholding_tax_account_id=wht.pk if wht else None,
            )
