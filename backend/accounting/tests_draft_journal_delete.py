"""حذف المسودة مسموح؛ القيد المرحّل أو الملغى لا يُحذف أبدًا.

قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): «القيد المرحّل ما يتحذفش خالص — لا من الشاشة
ولا من قاعدة البيانات. التصحيح بقيد عكسي». والمسودة ما دخلتش الدفاتر ولا
الأرصدة، فحذفها مسموح ويُسجَّل لقطة في التدقيق قبل اختفاء الصف.
"""

import datetime

from accounting.models import JournalEntry, JournalLine, allow_posted_delete
from core.tests_branch_scoping import make_company
from django.test import TestCase
from rest_framework.test import APIClient


class DraftJournalDeleteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _entry(self, status):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="مسودة إقفال",
            status=status,
        )

    def test_delete_draft_entry_allowed(self):
        entry = self._entry(JournalEntry.Status.DRAFT)
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_delete_posted_entry_refused(self):
        entry = self._entry(JournalEntry.Status.POSTED)
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_delete_cancelled_entry_refused(self):
        """الملغى سجل مقصود: يبقى في الدفاتر ولا يُحذف من الـAPI."""
        entry = self._entry(JournalEntry.Status.CANCELLED)
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_cancel_draft_keeps_row(self):
        """مسار الإلغاء يبقى متاحًا لمن يريد الاحتفاظ بأثر المسودة."""
        entry = self._entry(JournalEntry.Status.DRAFT)
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/cancel/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.CANCELLED)

    def test_cancel_posted_entry_refused(self):
        entry = self._entry(JournalEntry.Status.POSTED)
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/cancel/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 400, resp.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)


class JournalModelDeleteGuardTests(TestCase):
    """حارس الموديل: حتى سكربت أو queryset.delete() مايمسحش قيدًا مرحّلًا."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _entry(self, status):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="قيد اختبار الحارس",
            status=status,
        )

    def test_model_delete_posted_refused(self):
        from django.core.exceptions import ValidationError

        entry = self._entry(JournalEntry.Status.POSTED)
        with self.assertRaises(ValidationError):
            entry.delete()
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_queryset_delete_posted_refused(self):
        from django.core.exceptions import ValidationError

        entry = self._entry(JournalEntry.Status.POSTED)
        with self.assertRaises(ValidationError):
            JournalEntry.objects.filter(pk=entry.pk).delete()
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_queryset_delete_mixed_refused_entirely(self):
        """حذف جماعي فيه صف مرحّل واحد يُرفض كله — لا حذف جزئي صامت."""
        from django.core.exceptions import ValidationError

        draft = self._entry(JournalEntry.Status.DRAFT)
        posted = self._entry(JournalEntry.Status.POSTED)
        with self.assertRaises(ValidationError):
            JournalEntry.objects.filter(pk__in=[draft.pk, posted.pk]).delete()
        self.assertTrue(JournalEntry.objects.filter(pk=draft.pk).exists())
        self.assertTrue(JournalEntry.objects.filter(pk=posted.pk).exists())

    def test_queryset_delete_draft_allowed(self):
        draft = self._entry(JournalEntry.Status.DRAFT)
        JournalEntry.objects.filter(pk=draft.pk).delete()
        self.assertFalse(JournalEntry.objects.filter(pk=draft.pk).exists())


class JournalAdminDeleteLockedTests(TestCase):
    """الإدارة (Django admin) مسار حذف تانٍ — مقفول حتى للمشرف العام."""

    def test_admin_cannot_delete_journal_entry_or_line(self):
        from accounting.admin import JournalEntryAdmin, JournalLineAdmin

        from django.contrib import admin
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/")
        request.user = type(
            "U",
            (),
            {"is_active": True, "is_staff": True, "is_superuser": True, "has_perm": lambda *a, **k: True},
        )()
        entry_admin = JournalEntryAdmin(JournalEntry, admin.site)
        line_admin = JournalLineAdmin(JournalLine, admin.site)
        self.assertFalse(entry_admin.has_delete_permission(request))
        self.assertFalse(entry_admin.has_delete_permission(request, obj=None))
        self.assertFalse(line_admin.has_delete_permission(request))


class RestoreScopeAllowsPostedDeleteTests(TestCase):
    """الاسترداد لا يتوقف: حذف بيانات الشركة يمسح قيودها المرحّلة.

    حارس القيود يمنع المستخدم (والـAPI وأي سكربت) من حذف قيد مرحّل، لكن
    استعادة نسخة احتياطية تستبدل بيانات الشركة كلها — فالحذف هناك جزء من
    الاستبدال لا حذف يدوي. عيب حقيقى (ديسمبر ٢٠٢٦): الحارس أوقف مسار
    `backup/company_restore._delete_company_data` وأسقط تستات الاسترداد.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _posted(self):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="قيد مرحّل",
            status=JournalEntry.Status.POSTED,
        )

    def test_guard_still_blocks_outside_restore(self):
        entry = self._posted()
        with self.assertRaises(Exception):
            JournalEntry.objects.filter(pk=entry.pk).delete()
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_restore_scope_deletes_posted_entries(self):
        entry = self._posted()
        with allow_posted_delete():
            JournalEntry.objects.filter(company=self.company).delete()
        self.assertFalse(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_guard_is_closed_again_after_the_scope(self):
        entry = self._posted()
        with allow_posted_delete():
            pass
        with self.assertRaises(Exception):
            entry.delete()
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())
