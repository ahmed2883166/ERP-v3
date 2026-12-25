"""بنود موديول المحاسبة — دفعة ١٩ ديسمبر.

- M-001: الرصيد الافتتاحي للعميل/المورّد يقبل تاريخًا (قيد الافتتاحي بتاريخه).
- L-001: قيد الإقفال يجمع سطر الأرباح المرحلة لكل فرع مرة واحدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year
from accounting.models import JournalEntry
from accounting.services import post_journal
from accounting.tests import make_company
from core.models import FiscalYear
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening


class OpeningBalanceDateTests(TestCase):
    """M-001: تاريخ الرصيد الافتتاحي."""

    def setUp(self):
        self.company, self.user = make_company()
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)

    def test_customer_opening_uses_given_date(self):
        customer = create_customer_with_opening(
            company=self.company,
            name="عميل قديم",
            opening_balance=Decimal("5000"),
            opening_date=datetime.date(2025, 3, 10),
        )
        entry = JournalEntry.objects.get(source_type="customer_opening", source_id=str(customer.pk))
        self.assertEqual(entry.entry_date, datetime.date(2025, 3, 10))

    def test_supplier_opening_uses_given_date(self):
        supplier = create_supplier_with_opening(
            company=self.company,
            name="مورّد قديم",
            opening_balance=Decimal("3000"),
            opening_date=datetime.date(2025, 6, 1),
        )
        entry = JournalEntry.objects.get(source_type="supplier_opening", source_id=str(supplier.pk))
        self.assertEqual(entry.entry_date, datetime.date(2025, 6, 1))

    def test_future_opening_date_is_refused(self):
        future = datetime.date.today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            create_customer_with_opening(
                company=self.company,
                name="عميل",
                opening_balance=Decimal("1000"),
                opening_date=future,
            )
        self.assertFalse(JournalEntry.objects.filter(source_type="customer_opening").exists())

    def test_bad_opening_date_is_refused_clearly(self):
        with self.assertRaisesMessage(ValueError, "غير صحيح"):
            create_customer_with_opening(
                company=self.company,
                name="عميل",
                opening_balance=Decimal("1000"),
                opening_date="not-a-date",
            )

    def test_opening_date_inside_closed_period_is_refused(self):
        from core.models import Period

        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(2025, 3, 1),
        ).update(is_closed=True)
        with self.assertRaisesMessage(ValueError, "فترة محاسبية مفتوحة"):
            create_customer_with_opening(
                company=self.company,
                name="عميل",
                opening_balance=Decimal("1000"),
                opening_date=datetime.date(2025, 3, 15),
            )

    def test_default_is_fiscal_year_start_when_no_date_given(self):
        """سيارات ٦: رصيد افتتاحي بلا تاريخ يُرحَّل بأول السنة المالية الجارية.

        كان الافتراضي تاريخ اليوم، فرصيد «منذ بداية السنة» يظهر في الدفاتر
        بتاريخ فتح الملف ويحمّل الحركة والتقارير على شهر خاطئ. تغيّر الافتراضي
        بعد كتابة هذا التست، والعمر في تقارير الأعمار لا يتأثر (L-034: تاريخ
        افتراضي كهذا لا يُستخدم أساسًا للعمر)."""
        customer = create_customer_with_opening(company=self.company, name="عميل جديد", opening_balance=Decimal("700"))
        entry = JournalEntry.objects.get(source_type="customer_opening", source_id=str(customer.pk))
        fiscal_year = (
            FiscalYear.objects.filter(
                company=self.company,
                start_date__lte=datetime.date.today(),
                end_date__gte=datetime.date.today(),
            )
            .order_by("-start_date")
            .first()
        )
        self.assertIsNotNone(fiscal_year)
        self.assertEqual(entry.entry_date, fiscal_year.start_date)


class ClosingRetainedLineTests(TestCase):
    """L-001: سطر أرباح مرحلة واحد لكل فرع في قيد الإقفال."""

    def setUp(self):
        self.company, self.user = make_company()
        self.fiscal_year = create_fiscal_year(self.company, 2025)

    def _post_pl(self, date, revenue, expense, branch=None):
        if revenue:
            post_journal(
                company=self.company,
                entry_date=date,
                description="إيراد",
                lines=[
                    {"account": "1000", "debit": Decimal(revenue), "branch": branch},
                    {"account": "4000", "credit": Decimal(revenue), "branch": branch},
                ],
                branch=branch,
            )
        if expense:
            post_journal(
                company=self.company,
                entry_date=date,
                description="مصروف",
                lines=[
                    {"account": "6000", "debit": Decimal(expense), "branch": branch},
                    {"account": "1000", "credit": Decimal(expense), "branch": branch},
                ],
                branch=branch,
                confirm_negative_treasury=True,
            )

    def test_one_retained_line_per_branch(self):
        day = datetime.date(2025, 3, 1)
        self._post_pl(day, "10000", None)
        self._post_pl(day, "4000", None)
        self._post_pl(day, None, "3000")
        self._post_pl(day, None, "1500")

        _year, entry = close_fiscal_year(self.company, self.fiscal_year)

        retained_lines = [line for line in entry.lines.all() if line.account.code == "3200"]
        self.assertEqual(len(retained_lines), 1)
        # صافي الربح 10,000 + 4,000 − 3,000 − 1,500 = 9,500 دائنًا.
        self.assertEqual(retained_lines[0].credit, Decimal("9500.00"))
        self.assertEqual(retained_lines[0].debit, Decimal("0.00"))
        # القيد متوازن ويصفّر حسابات النتيجة.
        self.assertEqual(
            sum((line.debit for line in entry.lines.all()), Decimal("0")),
            sum((line.credit for line in entry.lines.all()), Decimal("0")),
        )
