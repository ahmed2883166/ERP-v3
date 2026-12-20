"""عدد استعلامات لوحة التحكم — ملف مستقل ليُشغَّل قبل الإصلاح أيضًا."""

from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.services import get_or_create_account, post_journal
from reports.services import dashboard_summary
from reports.tests import make_company


class DashboardQueryCountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد اختبار عدد الاستعلامات",
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal("500"), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal("500")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_dashboard_query_count_is_bounded(self):
        """اللوحة لا تفتح استعلامات لكل شهر في الرسم.

        الحد ارتفع من 30 إلى 31 بعد إضافة مصدر ذمة جديد للأعمار (تطبيق
        عربون حجز العربية): استعلام واحد ثابت لا يتبع عدد الشهور ولا عدد
        الفواتير — وهو ما يحميه هذا التست.
        """
        with CaptureQueriesContext(connection) as ctx:
            dashboard_summary(self.company)
        self.assertLessEqual(len(ctx.captured_queries), 31, "عدد استعلامات اللوحة ارتفع — راجع تجميع رسم الأشهر")
