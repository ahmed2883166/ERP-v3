"""اختبارات بداية السنة المالية: شهر الشركة، وإعادة بناء الفترات عند تعديل الحدود.

السنة المالية كانت تُبذر دائمًا ١ يناير – ٣١ ديسمبر، فشركة تفتح ١/٧ تجد سنة
ميلادية مزروعة تتعارض مع سنتها فيُرفض إنشاؤها. وهنا أيضًا: تعديل حدود سنة
بلا إعادة بناء الفترات يترك فترات خارج السنة أو أشهرًا بلا فترة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import post_journal
from core.models import Company, FiscalYear, User
from core.services import (
    create_company_with_setup,
    create_fiscal_year,
    fiscal_year_bounds,
)
from core.tests_branch_scoping import make_company


class FiscalYearBoundsTests(TestCase):
    """حدود السنة التي تغطي اليوم وتبدأ في الشهر المختار."""

    def test_july_start_covers_today(self):
        start, end = fiscal_year_bounds(7, datetime.date(2026, 12, 23))
        self.assertEqual(start, datetime.date(2026, 7, 1))
        self.assertEqual(end, datetime.date(2027, 6, 30))

    def test_july_start_before_july_belongs_to_previous_year(self):
        start, end = fiscal_year_bounds(7, datetime.date(2026, 3, 5))
        self.assertEqual(start, datetime.date(2025, 7, 1))
        self.assertEqual(end, datetime.date(2026, 6, 30))

    def test_invalid_month_is_refused(self):
        with self.assertRaises(ValueError):
            fiscal_year_bounds(13, datetime.date(2026, 1, 1))


class CompanyFirstFiscalYearTests(TestCase):
    """أول سنة مالية للشركة تتبع شهر بدايتها لا يناير المفروض."""

    def test_company_starting_in_july_gets_july_to_june_year(self):
        company = create_company_with_setup(name="شركة يوليو", fiscal_year_start_month=7)
        fy = FiscalYear.objects.get(company=company)
        start, end = fiscal_year_bounds(7, timezone.localdate())
        self.assertEqual((fy.start_date, fy.end_date), (start, end))
        self.assertEqual(fy.periods.count(), 12)
        self.assertEqual(fy.periods.order_by("start_date").first().start_date, start)
        self.assertEqual(fy.periods.order_by("start_date").last().end_date, end)
        self.assertEqual(fy.name, f"{start.year}/{end.year}")
        self.assertEqual(company.fiscal_year_start_month, 7)

    def test_default_company_keeps_calendar_year(self):
        company = create_company_with_setup(name="شركة يناير")
        fy = FiscalYear.objects.get(company=company)
        today = timezone.localdate()
        self.assertEqual(fy.start_date, datetime.date(today.year, 1, 1))
        self.assertEqual(fy.end_date, datetime.date(today.year, 12, 31))
        self.assertEqual(fy.name, str(today.year))

    def test_invalid_month_leaves_no_company_behind(self):
        with self.assertRaises(ValueError):
            create_company_with_setup(name="شركة شهر غلط", fiscal_year_start_month=13)
        self.assertFalse(FiscalYear.objects.filter(company__name="شركة شهر غلط").exists())


class FiscalYearDateEditRebuildsPeriodsTests(TestCase):
    """تعديل الحدود يعيد بناء الفترات على المدى الجديد."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.fy = create_fiscal_year(cls.company, 2024)
        cls.url = f"/api/core/fiscal-years/{cls.fy.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy.refresh_from_db()

    def test_shortening_year_rebuilds_periods(self):
        resp = self.client.patch(self.url, {"end_date": "2024-11-30"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.fy.refresh_from_db()
        self.assertEqual(self.fy.end_date, datetime.date(2024, 11, 30))
        periods = self.fy.periods.order_by("start_date")
        self.assertEqual(periods.count(), 11)
        self.assertEqual(periods.last().end_date, datetime.date(2024, 11, 30))
        # لا فترة تتجاوز حدود السنة الجديدة.
        self.assertFalse(self.fy.periods.filter(end_date__gt=self.fy.end_date).exists())

    def test_shifting_year_to_july_rebuilds_periods(self):
        resp = self.client.patch(
            self.url,
            {"name": "2024/2025", "start_date": "2024-07-01", "end_date": "2025-06-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.fy.refresh_from_db()
        periods = self.fy.periods.order_by("start_date")
        self.assertEqual(periods.count(), 12)
        self.assertEqual(periods.first().start_date, datetime.date(2024, 7, 1))
        self.assertEqual(periods.last().end_date, datetime.date(2025, 6, 30))

    def test_date_edit_with_posted_entry_inside_new_range_keeps_periods(self):
        # قيد مرحّل داخل المدى الجديد لا يمنع التعديل، والفترات تُبنى حوله.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 3, 10),
            description="قيد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("100")},
                {"account": "4000", "credit": Decimal("100")},
            ],
        )
        resp = self.client.patch(self.url, {"end_date": "2024-09-30"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.fy.refresh_from_db()
        self.assertEqual(self.fy.periods.order_by("start_date").last().end_date, datetime.date(2024, 9, 30))


class EmptyYearDeleteTests(TestCase):
    """السنة الفاضية تُحذف من الشاشة، والسنة التي عليها قيود تُرفض برسالة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.fy = create_fiscal_year(cls.company, 2023)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_empty_year_is_deleted(self):
        resp = self.client.delete(f"/api/core/fiscal-years/{self.fy.pk}/")
        self.assertEqual(resp.status_code, 204, getattr(resp, "data", None))
        self.assertFalse(FiscalYear.objects.filter(pk=self.fy.pk).exists())

    def test_year_with_posted_entry_is_refused_with_reason(self):
        post_journal(
            company=self.company,
            entry_date=datetime.date(2023, 4, 1),
            description="قيد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("50")},
                {"account": "4000", "credit": Decimal("50")},
            ],
        )
        resp = self.client.delete(f"/api/core/fiscal-years/{self.fy.pk}/")
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertIn("مرحّل", str(resp.data))
        self.assertTrue(FiscalYear.objects.filter(pk=self.fy.pk).exists())


class CompanySetupEndpointFiscalYearTests(TestCase):
    """شاشة «إضافة شركة جديدة» تمرّر الشهر حتى تُبنى السنة الصحيحة.

    الحقل كان يُتحقق منه في الـview ويُمرَّر إلى خدمة الإعداد الكامل التي
    لا تعرفه، فيرد الطلب بـTypeError (500) لكل شركة جديدة من الشاشة.
    """

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(username="root_fy", password="Pass-1234-x")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.superuser)

    def _post(self, **overrides):
        from core.tests_company_create_with_setup import URL, _payload

        return self.client.post(URL, _payload(**overrides), format="json")

    def test_screen_builds_the_year_from_the_chosen_month(self):
        resp = self._post(
            name="شركة الشاشة يوليو",
            fiscal_year_start_month=7,
            manager_data={"username": "mgr_fy", "password": "Pass-1234-x"},
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get(name="شركة الشاشة يوليو")
        fy = FiscalYear.objects.get(company=company)
        start, end = fiscal_year_bounds(7, timezone.localdate())
        self.assertEqual((fy.start_date, fy.end_date), (start, end))
        self.assertEqual(fy.periods.count(), 12)

    def test_screen_rejects_an_invalid_month(self):
        resp = self._post(
            name="شركة شهر غلط",
            fiscal_year_start_month=13,
            manager_data={"username": "mgr_fy2", "password": "Pass-1234-x"},
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("fiscal_year_start_month", resp.data)
        self.assertFalse(Company.objects.filter(name="شركة شهر غلط").exists())
