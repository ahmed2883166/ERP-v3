"""اختبارات تعديل الرصيد الافتتاحي — لا انحراف صامت بين دفتر الشريك
والأستاذ العام.

- التعديل العادي (PUT/PATCH) للرصيد الافتتاحي مرفوض (400) والرصيد
  والقيد بلا تغيير.
- إرسال القيمة نفسها مع تعديل حقول أخرى مسموح (توافق شاشة الشركاء).
- إجراء adjust-opening-balance يرحّل قيد فرق (1100 أو 2000 مقابل
  3100) ويسجّل السبب في سجل التدقيق، فيطابق الدفتر الأستاذ العام
  في كل المسارات.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


def subsidiary_customer_total(company):
    return sum(
        (Decimal(str(c.opening_balance or "0")) for c in Customer.objects.filter(company=company)),
        Decimal("0"),
    )


def subsidiary_supplier_total(company):
    return sum(
        (Decimal(str(s.opening_balance or "0")) for s in Supplier.objects.filter(company=company)),
        Decimal("0"),
    )


class OpeningAdjustmentTestBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=branch
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"

    def _create_customer(self, opening="50000"):
        resp = self.client.post(
            "/api/partners/customers/" + self.qs,
            {"name": "عميل اختبار", "opening_balance": opening},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _create_supplier(self, opening="50000"):
        resp = self.client.post(
            "/api/partners/suppliers/" + self.qs,
            {"name": "مورّد اختبار", "opening_balance": opening},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _assert_customer_matches_gl(self):
        self.assertEqual(subsidiary_customer_total(self.company), gl_balance(self.company, "1100"))

    def _assert_supplier_matches_gl(self):
        # 2000 دائن: رصيده في الأستاذ (مدين − دائن) سالب بمقدار الدفتر.
        self.assertEqual(subsidiary_supplier_total(self.company), -gl_balance(self.company, "2000"))


class CustomerOpeningTests(OpeningAdjustmentTestBase):
    def test_create_posts_opening_journal(self):
        data = self._create_customer("50000")
        self.assertEqual(data["opening_balance"], "50000.00")
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("50000"))
        self.assertEqual(gl_balance(self.company, "3100"), Decimal("-50000"))
        self._assert_customer_matches_gl()

    def test_plain_patch_cannot_change_opening_balance(self):
        data = self._create_customer("50000")
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.patch(
            f"/api/partners/customers/{data['id']}/" + self.qs,
            {"opening_balance": "70000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الرصيد الافتتاحي", resp.data["detail"])
        customer = Customer.objects.get(pk=data["id"])
        self.assertEqual(customer.opening_balance, Decimal("50000"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        self._assert_customer_matches_gl()

    def test_plain_put_cannot_change_opening_balance(self):
        data = self._create_customer("50000")
        resp = self.client.put(
            f"/api/partners/customers/{data['id']}/" + self.qs,
            {"name": "عميل اختبار", "opening_balance": "70000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Customer.objects.get(pk=data["id"]).opening_balance, Decimal("50000"))
        self._assert_customer_matches_gl()

    def test_update_with_same_opening_value_allowed(self):
        """شاشة الشركاء ترسل الرصيد الحالي مع كل تعديل — يمرّ دون أثر."""
        data = self._create_customer("50000")
        resp = self.client.put(
            f"/api/partners/customers/{data['id']}/" + self.qs,
            {"name": "عميل معدل", "opening_balance": "50000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["name"], "عميل معدل")
        self.assertEqual(Decimal(resp.data["opening_balance"]), Decimal("50000"))
        self._assert_customer_matches_gl()

    def test_adjust_opening_balance_up_posts_difference_journal(self):
        data = self._create_customer("50000")
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "70000", "reason": "تصحيح رصيد أول المدة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["opening_balance"]), Decimal("70000"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before + 1)
        # قيد الفرق 20000 فقط: 1100 يصبح 70000 لا 120000.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("70000"))
        self._assert_customer_matches_gl()
        log = (
            AuditLog.objects.filter(
                company=self.company, resource_type="customer", object_id=data["id"], action="update"
            )
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertEqual(log.details["old_opening_balance"], "50000.00")
        # المسلسل يحوّل المبلغ إلى Decimal بمنزلتين، فالتفصيل يخزّن "70000.00".
        self.assertEqual(Decimal(str(log.details["new_opening_balance"])), Decimal("70000"))
        self.assertEqual(log.details["difference"], "20000.00")
        self.assertEqual(log.details["reason"], "تصحيح رصيد أول المدة")

    def test_adjust_opening_balance_down_posts_difference_journal(self):
        data = self._create_customer("50000")
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "40000", "reason": "تسوية خطأ إدخال"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("40000"))
        self._assert_customer_matches_gl()

    def test_adjust_requires_reason(self):
        data = self._create_customer("50000")
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "70000", "reason": "  "},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Customer.objects.get(pk=data["id"]).opening_balance, Decimal("50000"))
        self._assert_customer_matches_gl()

    def test_adjust_same_value_refused(self):
        data = self._create_customer("50000")
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "50000", "reason": "بلا فرق"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self._assert_customer_matches_gl()

    def test_adjust_invalid_value_refused(self):
        data = self._create_customer("50000")
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "abc", "reason": "قيمة خاطئة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Customer.objects.get(pk=data["id"]).opening_balance, Decimal("50000"))
        self._assert_customer_matches_gl()


class SupplierOpeningTests(OpeningAdjustmentTestBase):
    def test_create_posts_opening_journal(self):
        data = self._create_supplier("50000")
        self.assertEqual(data["opening_balance"], "50000.00")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-50000"))
        self.assertEqual(gl_balance(self.company, "3100"), Decimal("50000"))
        self._assert_supplier_matches_gl()

    def test_plain_patch_cannot_change_opening_balance(self):
        data = self._create_supplier("50000")
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.patch(
            f"/api/partners/suppliers/{data['id']}/" + self.qs,
            {"opening_balance": "70000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الرصيد الافتتاحي", resp.data["detail"])
        supplier = Supplier.objects.get(pk=data["id"])
        self.assertEqual(supplier.opening_balance, Decimal("50000"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        self._assert_supplier_matches_gl()

    def test_adjust_opening_balance_up_and_down(self):
        data = self._create_supplier("50000")
        resp = self.client.post(
            f"/api/partners/suppliers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "70000", "reason": "تصحيح رصيد أول المدة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-70000"))
        self._assert_supplier_matches_gl()
        resp = self.client.post(
            f"/api/partners/suppliers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "30000", "reason": "تسوية"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-30000"))
        self._assert_supplier_matches_gl()
        log = (
            AuditLog.objects.filter(
                company=self.company, resource_type="supplier", object_id=data["id"], action="update"
            )
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertEqual(log.details["reason"], "تسوية")

    def test_adjust_requires_reason(self):
        data = self._create_supplier("50000")
        resp = self.client.post(
            f"/api/partners/suppliers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "70000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Supplier.objects.get(pk=data["id"]).opening_balance, Decimal("50000"))
        self._assert_supplier_matches_gl()

    def test_example_from_report_stays_reconciled(self):
        """مثال البلاغ: عميل 50000 ← 70000 عبر الإجراء لا عبر التعديل."""
        data = self._create_customer("50000")
        resp = self.client.post(
            f"/api/partners/customers/{data['id']}/adjust-opening-balance/" + self.qs,
            {"new_opening_balance": "70000", "reason": "مثال البلاغ"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(subsidiary_customer_total(self.company), Decimal("70000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("70000"))
        self.assertEqual(subsidiary_customer_total(self.company), gl_balance(self.company, "1100"))
