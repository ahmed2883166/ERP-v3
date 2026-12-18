"""تأريخ إعادة الاستحقاق بأول يوم مفتوح عند عكس فاتورة مجمعة (L-025)."""

import datetime

from core.models import FiscalYear, Period

from .services import first_open_entry_date
from .tests import LogisticsBase


class ReaccrualOpenDateTests(LogisticsBase):
    def _year_and_period(self, start, end):
        year = FiscalYear.objects.create(
            company=self.company,
            name=f"سنة {start.year}",
            start_date=start,
            end_date=end,
        )
        period = Period.objects.create(
            fiscal_year=year,
            name=f"فترة {start.month}",
            start_date=start,
            end_date=end,
        )
        return year, period

    def test_open_day_is_returned_unchanged(self):
        start = self.today.replace(day=1)
        end = (start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)
        self._year_and_period(start, end)
        self.assertEqual(first_open_entry_date(self.company, self.today), self.today)

    def test_closed_period_moves_the_reaccrual_to_the_first_open_day(self):
        start = self.today.replace(day=1)
        end = (start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)
        _year, period = self._year_and_period(start, end)
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        next_start = end + datetime.timedelta(days=1)
        next_end = (next_start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)
        self._year_and_period(next_start, next_end)
        self.assertEqual(first_open_entry_date(self.company, self.today), next_start)

    def test_no_open_period_raises_instead_of_posting_in_a_closed_one(self):
        start = self.today.replace(day=1)
        end = (start + datetime.timedelta(days=31)).replace(day=1) - datetime.timedelta(days=1)
        _year, period = self._year_and_period(start, end)
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        with self.assertRaisesMessage(ValueError, "لا توجد فترة محاسبية مفتوحة"):
            first_open_entry_date(self.company, self.today)
