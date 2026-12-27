"""المتبقي الصافي غير المستهلك للعرض — بند عالٍ ٣ (الشكل الضيق).

`remaining_amount` إجمالي (أساس مسارات ضريبة الدفعة)، والاعتراف يستهلك
الصافي وحده. فيبقى بعد إطفاء الجدول كاملًا رقم يساوي ضريبة الدفعة يظهر
كأنه متبقٍّ. `net_unconsumed_amount` هو رقم العرض: صفر عند الإطفاء
الكامل، الإجمالي قبل أي استهلاك، ونسبةً في المنتصف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from partners.models import Customer
from retail.models import CustomerAdvance
from retail.services import create_customer_advance, post_advance_schedule_line
from treasury.models import TreasuryAccount

from .tests import make_company  # noqa: F401  (اختبارات retail تُبنى على نفس المساعد)


class AdvanceNetUnconsumedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from modules.tests import make_company as _make

        cls.company, cls.user = _make()
        for year in (2024, 2025, 2026):
            try:
                create_fiscal_year(cls.company, year)
            except Exception:  # noqa: BLE001 — سنة موجودة مسبقًا
                pass
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("200000"),
            current_balance=Decimal("200000"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل مقدم")

    def _advance(self, amount="36000", tax_rate="14"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal(amount),
            advance_date=datetime.date(2024, 12, 1),
            created_by=self.user,
            tax_rate=Decimal(tax_rate),
            service_start_date=datetime.date(2025, 1, 1),
            service_months=12,
        )

    def test_before_any_recognition_equals_the_gross_paid(self):
        advance = self._advance()
        self.assertEqual(advance.net_unconsumed_amount, Decimal("36000.00"))
        # الأساس الضريبي لم يتغيّر
        self.assertEqual(advance.remaining_amount, Decimal("36000"))

    def test_after_full_amortization_is_zero(self):
        advance = self._advance()
        for line in advance.schedule_lines.order_by("sequence"):
            post_advance_schedule_line(line, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.net_unconsumed_amount, Decimal("0.00"))
        # الرقم الإجمالي يبقى كما هو (أساس مسارات الضريبة) — لا نغيّره
        self.assertEqual(advance.remaining_amount, Decimal("4421.05"))

    def test_partial_amortization_is_proportional(self):
        advance = self._advance()
        lines = list(advance.schedule_lines.order_by("sequence"))
        for line in lines[:6]:
            post_advance_schedule_line(line, created_by=self.user)
        advance.refresh_from_db()
        # نصف الجدول تقريبًا: فروق تقريب أسطر الإطفاء تسمح بفارق قرشين
        self.assertAlmostEqual(advance.net_unconsumed_amount, Decimal("18000.00"), delta=Decimal("0.02"))

    def test_untaxed_advance_matches_the_gross_remaining(self):
        advance = self._advance(tax_rate="0")
        self.assertEqual(advance.net_unconsumed_amount, Decimal("36000.00"))
        self.assertEqual(advance.net_amount, advance.amount)
        self.assertIsInstance(advance, CustomerAdvance)
