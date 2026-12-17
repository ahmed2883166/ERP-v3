"""اختبارات انحدار لثغرات المراجعة الخارجية في نواة النظام (CR-01…CR-05).

كل اختبار هنا يفشل على الكود قبل الإصلاح ويمر بعده:
- CR-01: تعديل «منع اعتماد المنشئ لمستنده» من واجهة الشركات كان متاحًا
  لصاحب core.manage، فيعطّله ثم يعتمد مستنده بنفسه.
- CR-02: حذف سنة مالية بها قيود مرحّلة/فترات مقفلة/قيد إقفال كان ينجح
  فتترك القيود بلا فترة وتُكسر المطابقة الشهرية.
- CR-03: تعديل حدود سنة مالية كان يترك قيودًا مرحّلة خارج كل فترة.
- CR-04: حذف شركة كان متاحًا لصاحب core.manage، ومع البيانات يرد 500.
- CR-05: حذف سنة مقفلة كان ينجح ويسقط قفلها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year
from accounting.services import post_journal
from audit.models import AuditLog
from core.models import Company, Currency, FiscalYear, User
from core.services import assert_not_self_approval, create_company_with_setup, create_fiscal_year
from core.tests_branch_scoping import make_company
from permissions.services import assign_role, seed_default_roles


class PreventSelfApprovalGuardTests(TestCase):
    """CR-01: إعداد فصل الأدوار لا يغيّره إلا المشرف العام، والتغيير يُسجَّل."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.url = f"/api/core/companies/{cls.company.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _superuser_client(self):
        root = User.objects.create_superuser(
            username="root",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        client = APIClient()
        client.force_authenticate(user=root)
        return root, client

    def test_manager_can_disable_for_own_company_and_audit_names_actor(self):
        # قرار أحمد (١٣/١٢/٢٠٢٦): مدير الشركة يغيّر الإعداد لشركته — شركة
        # بمحاسب واحد كانت لا تستطيع ترحيل أي مستند بلا تدخل المشرف العام.
        self.assertTrue(self.company.prevent_self_approval)
        resp = self.client.patch(self.url, {"prevent_self_approval": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertFalse(self.company.prevent_self_approval)
        entry = AuditLog.objects.filter(resource_type="company", action="update").order_by("-id").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("event"), "prevent_self_approval_changed")
        self.assertEqual(entry.details.get("old_value"), True)
        self.assertEqual(entry.details.get("new_value"), False)
        self.assertEqual(entry.details.get("actor_username"), self.user.username)
        self.assertEqual(entry.user_id, self.user.pk)

    def test_disabled_setting_lets_single_accountant_approve_own_document(self):
        self.client.patch(self.url, {"prevent_self_approval": False}, format="json")
        # الحارس يقرأ الإعداد من قاعدة البيانات لحظة الاعتماد، فبعد
        # التعطيل يعتمد المنشئ مستنده، وقبل التعطيل كان يُرفض.
        assert_not_self_approval(self.company.pk, self.user.pk, self.user)

    def test_enabled_setting_still_blocks_creator_approval(self):
        with self.assertRaises(ValueError):
            assert_not_self_approval(self.company.pk, self.user.pk, self.user)

    def test_manager_of_another_company_cannot_touch_this_company(self):
        other_company = create_company_with_setup(name="شركة مجاورة", currency_code="EGP", country="EG")
        other_branch = other_company.branches.filter(is_main=True).first()
        other_user = User.objects.create_user(
            username="admin2",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=other_company,
            branch=other_branch,
        )
        assign_role(other_user, seed_default_roles(other_company)["admin"], other_company, other_branch)
        client = APIClient()
        client.force_authenticate(user=other_user)
        resp = client.patch(self.url, {"prevent_self_approval": False}, format="json")
        self.assertEqual(resp.status_code, 404, resp.data)
        self.company.refresh_from_db()
        self.assertTrue(self.company.prevent_self_approval)

    def test_manager_can_send_the_same_value_and_edit_other_fields(self):
        resp = self.client.patch(self.url, {"prevent_self_approval": True, "phone": "01000000000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertEqual(self.company.phone, "01000000000")
        self.assertTrue(self.company.prevent_self_approval)

    def test_superuser_change_writes_audit_row_with_old_new_and_actor(self):
        root, client = self._superuser_client()
        resp = client.patch(self.url, {"prevent_self_approval": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertFalse(self.company.prevent_self_approval)
        entry = AuditLog.objects.filter(resource_type="company", action="update").order_by("-id").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("event"), "prevent_self_approval_changed")
        self.assertEqual(entry.details.get("old_value"), True)
        self.assertEqual(entry.details.get("new_value"), False)
        self.assertEqual(entry.details.get("actor_username"), root.username)
        self.assertEqual(entry.user_id, root.pk)


class FiscalYearDeleteGuardTests(TestCase):
    """CR-02: حذف سنة مالية لا يمر فوق قيود مرحّلة أو فترات مقفلة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.fy = create_fiscal_year(cls.company, 2024)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.fy.refresh_from_db()

    def _delete(self, fy):
        return self.client.delete(f"/api/core/fiscal-years/{fy.pk}/")

    def _post_entry(self, day=datetime.date(2024, 6, 15)):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("100")},
                {"account": "4000", "credit": Decimal("100")},
            ],
        )

    def test_empty_year_can_still_be_deleted(self):
        resp = self._delete(self.fy)
        self.assertEqual(resp.status_code, 204, getattr(resp, "data", None))

    def test_year_with_posted_entry_is_refused(self):
        self._post_entry()
        resp = self._delete(self.fy)
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertIn("مرحّل", str(resp.data))
        # السنة وفتراتها باقية كما هي.
        self.assertTrue(FiscalYear.objects.filter(pk=self.fy.pk).exists())
        self.assertEqual(self.fy.periods.count(), 12)

    def test_year_with_closed_period_is_refused(self):
        self.fy.periods.filter(name__startswith="مارس").update(is_closed=True)
        resp = self._delete(self.fy)
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertIn("مقفلة", str(resp.data))
        self.assertTrue(FiscalYear.objects.filter(pk=self.fy.pk).exists())


class ClosedFiscalYearDeleteTests(TestCase):
    """CR-05: السنة المقفلة لا تُحذف فيسقط قفلها ويبقى قيد إقفالها معلّقًا.

    الحارس في CR-02 يغطيها (قيد إقفال + فترات مقفلة)، وهذا الاختبار
    يثبّت الحالة نفسها صراحةً: القفل والقيود تبقى بعد محاولة الحذف.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2024)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 5, 10),
            description="إيراد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("500")},
                {"account": "4000", "credit": Decimal("500")},
            ],
        )
        self.fy, self.closing_entry = close_fiscal_year(self.company, self.fy, user=self.user)

    def test_closed_year_is_refused_and_keeps_its_lock(self):
        self.assertTrue(self.fy.is_closed)
        self.assertIsNotNone(self.closing_entry)
        resp = self.client.delete(f"/api/core/fiscal-years/{self.fy.pk}/")
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertIn("إقفال", str(resp.data))
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        self.assertEqual(self.fy.closing_entry_id, self.closing_entry.pk)
        self.assertFalse(self.fy.periods.filter(is_closed=False).exists())


class FiscalYearDateChangeGuardTests(TestCase):
    """CR-03: تعديل حدود السنة لا يترك قيودًا مرحّلة خارج الفترات."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.fy = create_fiscal_year(cls.company, 2024)
        cls.url = f"/api/core/fiscal-years/{cls.fy.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.fy.refresh_from_db()

    def test_shrinking_year_below_posted_entry_is_refused(self):
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 11, 20),
            description="قيد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("100")},
                {"account": "4000", "credit": Decimal("100")},
            ],
        )
        resp = self.client.patch(self.url, {"end_date": "2024-06-30"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("مرحّل", str(resp.data))
        self.fy.refresh_from_db()
        self.assertEqual(self.fy.end_date, datetime.date(2024, 12, 31))

    def test_year_without_entries_accepts_date_edit(self):
        resp = self.client.patch(self.url, {"end_date": "2024-11-30"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.fy.refresh_from_db()
        self.assertEqual(self.fy.end_date, datetime.date(2024, 11, 30))

    def test_date_change_touching_closed_period_is_refused(self):
        self.fy.periods.filter(name__startswith="يناير").update(is_closed=True)
        resp = self.client.patch(self.url, {"start_date": "2024-02-01"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("مقفلة", str(resp.data))


class CompanyDeleteGuardTests(TestCase):
    """CR-04: حذف الشركة للمشرف العام وحده، ورفض مفهوم بدل 500."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.url = f"/api/core/companies/{cls.company.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _superuser_client(self):
        root = User.objects.create_superuser(
            username="root",
            password="<redacted>",
            role=User.Role.ADMIN,
        )
        client = APIClient()
        client.force_authenticate(user=root)
        return root, client

    def test_manager_cannot_delete_company(self):
        resp = self.client.delete(self.url)
        self.assertEqual(resp.status_code, 403, getattr(resp, "data", None))
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())

    def test_protected_company_returns_400_not_500(self):
        from hr.models import Department

        _root, client = self._superuser_client()
        Department.objects.create(company=self.company, code="D1", name_ar="إدارة")
        resp = client.delete(self.url)
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())
        # لا سطر تدقيق بحذف لم يحدث.
        self.assertFalse(AuditLog.objects.filter(resource_type="company", action="delete").exists())

    def test_superuser_deletes_empty_company_and_audits_it(self):
        root, client = self._superuser_client()
        empty = Company.objects.create(name="شركة فارغة", currency=Currency.objects.first())
        resp = client.delete(f"/api/core/companies/{empty.pk}/")
        self.assertEqual(resp.status_code, 204, getattr(resp, "data", None))
        self.assertFalse(Company.objects.filter(pk=empty.pk).exists())
        entry = AuditLog.objects.filter(resource_type="company", action="delete").order_by("-id").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("snapshot", {}).get("id"), empty.pk)
        self.assertEqual(entry.details.get("actor_username"), root.username)
