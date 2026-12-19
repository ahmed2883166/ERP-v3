"""قفل الفترة الشهرية (بند جديد): إقفال شهر/فتحه بإذن إداري وتدقيق.

البنية كانت موجودة (Period.is_closed وpost_journal يرفض الترحيل في فترة
مقفلة) لكن لا سبيل لقفل شهر ولا لفتحه، ولا تسجيل تدقيق. هنا:
- close/reopen على /api/core/periods/{id}/ بـassert_company_wide_admin.
- الفتح مرفوض إن كان بعد الفترة أي ترحيل (حماية الأرصدة المنشورة).
- كل إجراء يُسجَّل في التدقيق، والترحيل داخل فترة مقفلة يُرفض برسالة عربية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal
from audit.models import AuditLog
from core.services import create_fiscal_year
from retail.tests import make_approver, make_company


class PeriodLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.fy = create_fiscal_year(cls.company, 2024)
        cls.period = cls.fy.periods.get(start_date=datetime.date(2024, 3, 1))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.period.refresh_from_db()

    def _post_entry(self, day):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار قفل الفترة",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _close(self, period=None):
        return self.client.post(f"/api/core/periods/{(period or self.period).pk}/close/", {}, format="json")

    def _reopen(self, period=None):
        return self.client.post(f"/api/core/periods/{(period or self.period).pk}/reopen/", {}, format="json")

    def test_admin_closes_a_month_and_it_is_audited(self):
        response = self._close()
        self.assertEqual(response.status_code, 200, response.content)
        self.period.refresh_from_db()
        self.assertTrue(self.period.is_closed)
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company, resource_type="accounting_period", object_id=self.period.pk, action="close"
            ).exists()
        )

    def test_posting_inside_a_closed_month_is_rejected(self):
        self.assertEqual(self._close().status_code, 200)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            self._post_entry(datetime.date(2024, 3, 15))
        # الشهر التالي مفتوح: القيد نفسه يمرّ هناك.
        entry = self._post_entry(datetime.date(2024, 4, 2))
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

    def test_reopen_is_refused_when_later_entries_exist(self):
        self.assertEqual(self._close().status_code, 200)
        self._post_entry(datetime.date(2024, 5, 10))
        response = self._reopen()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("قيود مرحّلة بعدها", str(response.data))
        self.period.refresh_from_db()
        self.assertTrue(self.period.is_closed)

    def test_reopen_works_when_nothing_came_after_and_is_audited(self):
        self.assertEqual(self._close().status_code, 200)
        response = self._reopen()
        self.assertEqual(response.status_code, 200, response.content)
        self.period.refresh_from_db()
        self.assertFalse(self.period.is_closed)
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company, resource_type="accounting_period", object_id=self.period.pk, action="reopen"
            ).exists()
        )
        # وبعد الفتح يمرّ الترحيل داخل الشهر.
        self._post_entry(datetime.date(2024, 3, 15))

    def test_reopen_after_later_postings_needs_an_explicit_confirmation_and_reason(self):
        # M-028: الرفض المطلق كان يقفل الشهر على المحاسب. المسار: تأكيد
        # صريح + سبب مكتوب + تدقيق.
        self.assertEqual(self._close().status_code, 200)
        self._post_entry(datetime.date(2024, 5, 10))

        no_reason = self.client.post(
            f"/api/core/periods/{self.period.pk}/reopen/",
            {"confirm_later_postings": True},
            format="json",
        )
        self.assertEqual(no_reason.status_code, 400, no_reason.content)
        self.assertIn("سبب", str(no_reason.data))
        self.period.refresh_from_db()
        self.assertTrue(self.period.is_closed)

        confirmed = self.client.post(
            f"/api/core/periods/{self.period.pk}/reopen/",
            {"confirm_later_postings": True, "reason": "تصحيح قيد مارس بعد ترحيل مايو"},
            format="json",
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        self.period.refresh_from_db()
        self.assertFalse(self.period.is_closed)
        log = AuditLog.objects.get(
            company=self.company,
            resource_type="accounting_period",
            object_id=self.period.pk,
            action="reopen",
        )
        self.assertEqual(log.details["later_posting_override"]["later_entry_date"], "2024-05-10")
        self.assertIn("تصحيح قيد مارس", log.details["later_posting_override"]["reason"])
        # وبعد الفتح يمرّ الترحيل داخل الشهر.
        self._post_entry(datetime.date(2024, 3, 20))

    def test_non_admin_cannot_close_or_reopen(self):
        approver = make_approver(self.company, self.branch)
        self.client.force_authenticate(user=approver)
        self.assertEqual(self._close().status_code, 403)
        self.period.refresh_from_db()
        self.assertFalse(self.period.is_closed)
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self._close().status_code, 200)
        self.client.force_authenticate(user=approver)
        self.assertEqual(self._reopen().status_code, 403)

    def test_period_closed_by_year_close_is_not_reopened_alone(self):
        self.period.is_closed = True
        self.period.closed_by_year_close = True
        self.period.save(update_fields=["is_closed", "closed_by_year_close"])
        response = self._reopen()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("إقفال السنة", str(response.data))

    def test_closing_an_already_closed_period_is_rejected(self):
        self.assertEqual(self._close().status_code, 200)
        self.assertEqual(self._close().status_code, 400)
