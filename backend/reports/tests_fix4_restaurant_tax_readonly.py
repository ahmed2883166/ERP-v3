"""مطاعم 11 (دفعة 4): تقرير ضريبة المطعم قراءة بلا كتابة.

``_restaurant_tax_totals`` كان يستدعي ``get_or_create_account``
لـ2100 و4000 أثناء قراءة التقرير، ففتح تقرير ضريبة لشركة بلا
الحسابين يزرعهما في شجرتها. الغائب يعني لا قيود عليه أصلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from reports.services import _restaurant_tax_totals


class RestaurantTaxReadOnlyTests(TestCase):
    def test_missing_accounts_are_not_created_by_reading(self):
        company = create_company_with_setup(name="شركة مطعم بلا حسابي الضريبة")
        seed_default_chart(company)
        # حذف الحسابين كما في شركة قديمة لم يُزرعا فيها (لا قيود عليهما).
        ChartOfAccount.objects.filter(company=company, code__in=("2100", "4000")).delete()
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2100").exists())

        result = _restaurant_tax_totals(company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))

        self.assertEqual(result["count"], 0)
        self.assertEqual(result["tax"], Decimal("0"))
        self.assertEqual(result["subtotal"], Decimal("0"))
        # القراءة لم تكتب: الحسابان ما زالا غائبين بعد التقرير.
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code__in=("2100", "4000")).exists())
