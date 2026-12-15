"""اختبارات مراكز التكلفة: CRUD + إسنادها لسطور القيود."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account, post_journal, reverse_journal
from core.models import User
from core.services import create_company_with_setup
from cost_centers.models import CostCenter
from purchasing.tests import make_company
from reports.services import analytical_expenses


class CostCenterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_crud_and_duplicate_code(self):
        resp = self.client.post(
            "/api/cost_centers/cost-centers/",
            {"code": "CC-1", "name": "إدارة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        center_id = resp.data["id"]
        # كود مكرر في الشركة نفسها — مرفوض.
        resp = self.client.post(
            "/api/cost_centers/cost-centers/",
            {"code": "CC-1", "name": "مكرر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(f"/api/cost_centers/cost-centers/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 1)
        resp = self.client.delete(f"/api/cost_centers/cost-centers/{center_id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(CostCenter.objects.filter(pk=center_id).exists())

    def test_cost_center_on_journal_line_via_service(self):
        center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        entry = post_journal(
            company=self.company,
            entry_date="2026-12-04",
            description="مصروف",
            lines=[
                {
                    "account": get_account(self.company, "6000"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                    "cost_center": center,
                },
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )
        line = JournalLine.objects.get(entry=entry, account__code="6000")
        self.assertEqual(line.cost_center, center)
        # سطر بلا مركز يبقى بلا مركز.
        other = JournalLine.objects.get(entry=entry, account__code="1000")
        self.assertIsNone(other.cost_center)

    def test_cost_center_on_journal_line_via_api(self):
        center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "confirm_negative_treasury": True,
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": center.id,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        line = [l for l in resp.data["lines"] if l["account_code"] == "6000"][0]
        self.assertEqual(line["cost_center"], center.id)
        self.assertEqual(line["cost_center_code"], "CC-A")

    def test_unknown_or_foreign_cost_center_rejected(self):
        # معرّف غير موجود.
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": 99999,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        # مركز من شركة أخرى.
        other_company = create_company_with_setup(name="شركة أخرى")
        foreign = CostCenter.objects.create(company=other_company, code="CC-X", name="أجنبي")
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": foreign.id,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)


class CostCenterUsageGuardTests(TestCase):
    """حماية التاريخ التحليلي: لا حذف لمركز مستخدم، ولا قيد جديد على
    مركز معطّل، ولا مركز على سطر ليس من سطور المصروفات."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        self.day = datetime.date(2026, 12, 4)

    def _expense(self, *, center=None, account="6000", amount="100"):
        return post_journal(
            company=self.company,
            entry_date=self.day,
            description="مصروف اختبار",
            lines=[
                {
                    "account": get_account(self.company, account),
                    "debit": Decimal(amount),
                    "credit": Decimal("0"),
                    "cost_center": center,
                },
                {
                    "account": get_account(self.company, "1000"),
                    "debit": Decimal("0"),
                    "credit": Decimal(amount),
                },
            ],
            confirm_negative_treasury=True,
        )

    def _journal_payload(self, *, account="6000", center_id=None):
        line = {"account": get_account(self.company, account).id, "debit": "100", "credit": "0"}
        if center_id is not None:
            line["cost_center"] = center_id
        return {
            "company": self.company.id,
            "entry_date": "2026-12-04",
            "description": "مصروف",
            "confirm_negative_treasury": True,
            "lines": [line, {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"}],
        }

    def _analytical(self):
        return analytical_expenses(self.company, self.day, self.day)

    def test_delete_refused_when_used_and_deactivation_is_the_path(self):
        entry = self._expense(center=self.center)
        before = self._analytical()
        self.assertEqual(Decimal(before["grand_total"]), Decimal("100.00"))

        # الحذف مرفوض برسالة عربية توجّه للتعطيل.
        resp = self.client.delete(f"/api/cost_centers/cost-centers/{self.center.id}/")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("عطّله", resp.data["detail"])
        self.assertTrue(CostCenter.objects.filter(pk=self.center.id).exists())
        # السطر التاريخي ما زال على مركزه، والتقرير التحليلي لم يتغيّر.
        line = JournalLine.objects.get(entry=entry, account__code="6000")
        self.assertEqual(line.cost_center, self.center)
        self.assertEqual(self._analytical(), before)

        # التعطيل هو المسار المتاح: ينجح ويُبقي السطر والتقرير كما هما.
        resp = self.client.patch(
            f"/api/cost_centers/cost-centers/{self.center.id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(resp.data["is_active"])
        self.assertEqual(self._analytical(), before)
        # ومع ذلك يبقى الحذف مرفوضًا: التعطيل لا يفرّغ السطور التاريخية.
        resp = self.client.delete(f"/api/cost_centers/cost-centers/{self.center.id}/")
        self.assertEqual(resp.status_code, 400)

    def test_delete_allowed_when_never_used(self):
        resp = self.client.delete(f"/api/cost_centers/cost-centers/{self.center.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(CostCenter.objects.filter(pk=self.center.id).exists())

    def test_posting_to_inactive_center_refused(self):
        self.center.is_active = False
        self.center.save(update_fields=["is_active"])
        with self.assertRaisesMessage(ValueError, "معطّل"):
            self._expense(center=self.center)
        resp = self.client.post(
            "/api/accounting/journals/",
            self._journal_payload(center_id=self.center.id),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("معطّل", resp.data["detail"])
        # لا سطر ولا قيد أُنشئ بالمركز المعطّل.
        self.assertFalse(JournalLine.objects.filter(cost_center=self.center).exists())

    def test_reversal_inherits_center_after_deactivation(self):
        entry = self._expense(center=self.center)
        self.center.is_active = False
        self.center.save(update_fields=["is_active"])
        # القيد القديم يبقى قابلًا للعكس ومركزه يُنسخ كما هو.
        reversal = reverse_journal(entry, created_by=self.user)
        line = JournalLine.objects.get(entry=reversal, account__code="6000")
        self.assertEqual(line.cost_center, self.center)
        # الأصل يبقى في يومه، وقيد العكس يقع في يوم العكس على المركز نفسه.
        self.assertEqual(Decimal(self._analytical()["grand_total"]), Decimal("100.00"))
        today = datetime.date.today()
        reversal_day = analytical_expenses(self.company, today, today)
        self.assertEqual(Decimal(reversal_day["grand_total"]), Decimal("-100.00"))

    def test_cost_center_refused_on_non_expense_account(self):
        # حساب أصل: مركز التكلفة لا يُسند إليه.
        with self.assertRaisesMessage(ValueError, "6xxx"):
            self._expense(center=self.center, account="1000")
        # تكلفة البضاعة المباعة (5000) مصروف في الدليل لكنها خارج نطاق
        # التقرير التحليلي (6xxx)، فلا تُقبل بمركز يضيع بلا أثر.
        with self.assertRaisesMessage(ValueError, "6xxx"):
            self._expense(center=self.center, account="5000")
        resp = self.client.post(
            "/api/accounting/journals/",
            self._journal_payload(account="1000", center_id=self.center.id),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("6xxx", resp.data["detail"])
        self.assertFalse(JournalLine.objects.filter(cost_center=self.center).exists())

    def test_reversal_inherits_legacy_center_on_non_expense_line(self):
        # سطر قديم أُسند فيه مركز على حساب خارج نطاق التقرير (قبل القاعدة)
        # يبقى قابلًا للعكس: العكس ينسخ المركز كما هو بلا فحص.
        entry = post_journal(
            company=self.company,
            entry_date=self.day,
            description="تكلفة بضاعة",
            lines=[
                {"account": get_account(self.company, "5000"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1200"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
        )
        JournalLine.objects.filter(entry=entry, account__code="5000").update(cost_center=self.center)
        reversal = reverse_journal(entry, created_by=self.user)
        line = JournalLine.objects.get(entry=reversal, account__code="5000")
        self.assertEqual(line.cost_center, self.center)


# لوحة الإدارة تُصيّر وسوم static عبر تخزين manifest (whitenoise) الذي
# يحتاج collectstatic قبل الاختبارات؛ يُستبدل بتخزين الملفات المباشر
# هنا فقط، فالأثر المطلوب اختباره هو صلاحية الحذف لا الأصول الساكنة.
@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class CostCenterAdminGuardTests(TestCase):
    """اللوحة (/admin/) مسار حذف ثانٍ — نفس قاعدة الواجهة عليه."""

    def setUp(self):
        self.company, self.branch, _user = make_company()
        self.superuser = User.objects.create_superuser(
            username="root", email="root@example.com", password="root-pass-123"
        )
        self.client.force_login(self.superuser)
        self.center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        post_journal(
            company=self.company,
            entry_date="2026-12-04",
            description="مصروف",
            lines=[
                {
                    "account": get_account(self.company, "6000"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                    "cost_center": self.center,
                },
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )
        self.free = CostCenter.objects.create(company=self.company, code="CC-B", name="مبيعات")

    def test_admin_refuses_deleting_referenced_center(self):
        resp = self.client.post(f"/admin/cost_centers/costcenter/{self.center.id}/delete/", {"post": "yes"})
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(CostCenter.objects.filter(pk=self.center.id).exists())

    def test_admin_deletes_unused_center(self):
        resp = self.client.post(f"/admin/cost_centers/costcenter/{self.free.id}/delete/", {"post": "yes"})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(CostCenter.objects.filter(pk=self.free.id).exists())

    def test_admin_bulk_delete_skips_used_and_reports(self):
        resp = self.client.post(
            "/admin/cost_centers/costcenter/",
            {
                "action": "delete_selected",
                "_selected_action": [str(self.center.pk), str(self.free.pk)],
                "post": "yes",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        # المستخدم يبقى، وغير المستخدم يُحذف، والسبب مكتوب بالعربية.
        self.assertTrue(CostCenter.objects.filter(pk=self.center.pk).exists())
        self.assertFalse(CostCenter.objects.filter(pk=self.free.pk).exists())
        self.assertContains(resp, "عطّله")

    def test_admin_bulk_confirmation_lists_only_deletable(self):
        resp = self.client.post(
            "/admin/cost_centers/costcenter/",
            {"action": "delete_selected", "_selected_action": [str(self.center.pk), str(self.free.pk)]},
        )
        self.assertEqual(resp.status_code, 200)
        deletable = str(resp.context["deletable_objects"])
        self.assertIn("CC-B", deletable)
        self.assertNotIn("CC-A", deletable)
