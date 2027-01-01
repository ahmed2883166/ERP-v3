"""أول يوم مفتوح لتأريخ إعادة الاستحقاق (L-025).

عكس فاتورة مجمعة يعيد إثبات الإيراد غير المفوتر بتاريخ قيد العكس؛ لو
كانت فترته أُقفلت، فالقيد يُؤرَّخ بأول يوم مفتوح — لا في فترة مقفلة ولا
بلا إثبات إطلاقًا.
"""

import datetime

from django.test import TestCase

from accounting.services import first_open_entry_date, seed_default_chart
from core.models import FiscalYear, Period
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules


class FirstOpenEntryDateTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)
        self.month_end = (self.month_start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)

    def _year_and_period(self, start, end):
        # سنة مالية تغطي المدى: تُعاد السنة القائمة إن وُجدت (إعداد الشركة
        # ينشئ سنة «النهاردة»)، وإنشاء سنة متداخلة يخالف قيد عدم التداخل.
        year = (
            FiscalYear.objects.filter(company=self.company, start_date__lte=start, end_date__gte=end)
            .order_by("start_date")
            .first()
        )
        if year is None:
            year = FiscalYear.objects.create(
                company=self.company,
                name=f"سنة {start.year}",
                start_date=start,
                end_date=end,
            )
        return Period.objects.create(
            fiscal_year=year,
            name=f"فترة {start.month}",
            start_date=start,
            end_date=end,
        )

    def test_open_day_is_returned_unchanged(self):
        self._year_and_period(self.month_start, self.month_end)
        self.assertEqual(first_open_entry_date(self.company, self.today), self.today)

    def test_closed_period_moves_the_reaccrual_to_the_first_open_day(self):
        period = self._year_and_period(self.month_start, self.month_end)
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        next_start = self.month_end + datetime.timedelta(days=1)
        next_end = (next_start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)
        self._year_and_period(next_start, next_end)
        self.assertEqual(first_open_entry_date(self.company, self.today), next_start)

    def test_uncovered_date_with_periods_present_is_not_returned(self):
        """تاريخ بلا فترة تغطيه والشركة عندها فترات = مقفول، لا يُعاد كما هو."""
        period = self._year_and_period(self.month_start, self.month_end)
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        # تاريخ خارج أي سنة مالية للشركة (لا فترة تغطيه): `month_end + 40`
        # يقع داخل السنة الحالية في أول يناير فتصبح له فترة ويُعاد بدل رفضه.
        future = datetime.date(self.today.year + 2, 1, 1)
        with self.assertRaisesMessage(ValueError, "لا توجد فترة محاسبية مفتوحة"):
            first_open_entry_date(self.company, future)

    def test_no_open_period_raises_instead_of_posting_in_a_closed_one(self):
        period = self._year_and_period(self.month_start, self.month_end)
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        # شرط التست صريح: الشركة بلا أي فترة مفتوحة على الإطلاق (كانت
        # الفترات المفتوحة تأتي ضمنيًا من إعداد الشركة، وقد تتغيّر).
        Period.objects.filter(fiscal_year__company=self.company).update(is_closed=True)
        self.assertFalse(Period.objects.filter(fiscal_year__company=self.company, is_closed=False).exists())
        with self.assertRaisesMessage(ValueError, "لا توجد فترة محاسبية مفتوحة"):
            first_open_entry_date(self.company, self.today)
