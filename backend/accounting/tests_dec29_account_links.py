"""شاشة ربط الحسابات المحاسبية — كل روابط الشركة في مكان واحد.

الاكتشاف من الموديلات لا قائمة مكتوبة: أي ربط جديد يُضاف إلى
AccountingSettings يظهر في الشاشة تلقائيًا. والتعديل يتحقق من أن الحساب
من دليل الشركة، نشط، ونوعه يطابق الدور حين يكون للدور نوع.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.account_links import account_link_sections
from accounting.models import AccountingSettings, ChartOfAccount
from modules.services import activate_activity
from purchasing.tests import make_company

URL = "/api/accounting/account-links/"


def _account(company, code, name, kind, *, active=True):
    return ChartOfAccount.objects.get_or_create(
        company=company,
        code=code,
        defaults={"name_ar": name, "kind": kind, "is_active": active},
    )[0]


class AccountLinksTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # الشاشة بقت تعرض حقول نشاط الشركة وحده؛ التست بيقارن قائمة الحقول
        # الكاملة، فبيفعّل الأنشطة اللي بتملكها (النقل والطبي والاستيراد).
        for activity in ("logistics", "medical", "foreigntrade", "cartrade"):
            activate_activity(self.company, activity)
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _rows(self, payload):
        return [row for section in payload["sections"] for row in section["rows"]]

    def test_lists_every_account_field_on_settings_models(self):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200, response.content)
        rows = self._rows(response.json())
        # الحقول المفردة فقط (FK/O2O). الحقول المتعددة (interest_expense_accounts)
        # علاقة متعددة لا ربط واحد، ولها شاشتها الخاصة.
        expected = [
            field.name
            for field in AccountingSettings._meta.get_fields()
            if (getattr(field, "many_to_one", False) or getattr(field, "one_to_one", False))
            and getattr(getattr(field, "related_model", None), "__name__", "") == "ChartOfAccount"
        ]
        listed = {row["field"] for row in rows if row["source"] == "accounting"}
        self.assertEqual(listed, set(expected))
        # روابط الموديلات الأخرى موجودة كذلك.
        sources = {row["source"] for row in rows}
        self.assertTrue({"accounting", "company", "salesman_commission", "vat_filing_penalty"} <= sources)

    def test_patch_sets_account(self):
        account = _account(self.company, "2300", "مخصص إجازات", ChartOfAccount.Kind.LIABILITY)
        response = self.client.patch(
            URL, {"source": "accounting", "field": "leave_provision_account", "account": account.pk}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        settings_row = AccountingSettings.objects.get(company=self.company)
        self.assertEqual(settings_row.leave_provision_account_id, account.pk)

    def test_patch_clears_account(self):
        account = _account(self.company, "2301", "مخصص إجازات مؤقت", ChartOfAccount.Kind.LIABILITY)
        AccountingSettings.objects.update_or_create(company=self.company, defaults={"leave_provision_account": account})
        response = self.client.patch(
            URL, {"source": "accounting", "field": "leave_provision_account", "account": None}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(AccountingSettings.objects.get(company=self.company).leave_provision_account_id)

    def test_rejects_account_from_another_company(self):
        from core.models import Company

        other = Company.objects.create(name="شركة تانية للروابط", currency=self.company.currency)
        foreign = ChartOfAccount.objects.create(
            company=other, code="2300", name_ar="مخصص شركة تانية", kind=ChartOfAccount.Kind.LIABILITY
        )
        response = self.client.patch(
            URL, {"source": "accounting", "field": "leave_provision_account", "account": foreign.pk}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("شركة أخرى", response.json()["detail"])

    def test_rejects_inactive_account(self):
        inactive = _account(self.company, "2399", "حساب موقوف", ChartOfAccount.Kind.LIABILITY, active=False)
        response = self.client.patch(
            URL, {"source": "accounting", "field": "leave_provision_account", "account": inactive.pk}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("غير نشط", response.json()["detail"])

    def test_rejects_unknown_field(self):
        response = self.client.patch(
            URL, {"source": "accounting", "field": "not_a_field", "account": None}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_rejects_wrong_kind_for_role(self):
        expense = _account(self.company, "5398", "مصروف بدل التزام", ChartOfAccount.Kind.EXPENSE)
        with mock.patch.dict(
            "accounting.account_links.REQUIRED_KIND", {"leave_provision_account": ChartOfAccount.Kind.LIABILITY}
        ):
            response = self.client.patch(
                URL, {"source": "accounting", "field": "leave_provision_account", "account": expense.pk}, format="json"
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("نوعه", response.json()["detail"])

    def test_sections_cover_commission_and_penalty_links(self):
        sections = account_link_sections(self.company)
        rows = [row for section in sections for row in section["rows"]]
        fields = {(row["source"], row["field"]) for row in rows}
        self.assertIn(("salesman_commission", "expense_account"), fields)
        self.assertIn(("salesman_commission", "payable_account"), fields)
        self.assertIn(("vat_filing_penalty", "expense_account"), fields)
        self.assertIn(("company", "customs_transit_account"), fields)


class SingleEditorTests(TestCase):
    """مكان تعديل واحد لكل ربط: اللي ليه شاشة خاصة يُعرض هنا ولا يُعدَّل."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # الشاشة بقت تعرض حقول نشاط الشركة وحده؛ ربط تقسيط العربيات مصدره
        # نشاط cartrade، فالتست بيفعّله عشان يفحص صفوفه (الفحص نفسه ما اتغيرش).
        # الشاشة بقت تعرض حقول نشاط الشركة وحده؛ ربط تقسيط العربيات مصدره
        # نشاط cartrade وحساب الرسوم الجمركية قسم foreigntrade، فالتست بيفعّل
        # النشاطين عشان يفحص صفوفهم (الفحص نفسه ما اتغيرش).
        for activity in ("cartrade", "foreigntrade"):
            activate_activity(self.company, activity)
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _row(self, source, field):
        rows = [row for section in account_link_sections(self.company) for row in section["rows"]]
        return next(row for row in rows if row["source"] == source and row["field"] == field)

    def test_own_screen_fields_are_read_only_in_the_screen(self):
        row = self._row("accounting", "unbilled_revenue_account")
        self.assertFalse(row["editable"])
        self.assertEqual(row["own_screen_path"], "/accounting/accounts")
        self.assertEqual(row["own_screen_label"], "دليل الحسابات")
        self.assertFalse(self._row("early_settlement", "discount_account")["editable"])
        self.assertFalse(self._row("vat_filing_penalty", "expense_account")["editable"])

    def test_fields_without_own_screen_stay_editable(self):
        self.assertTrue(self._row("accounting", "leave_provision_account")["editable"])
        self.assertTrue(self._row("salesman_commission", "expense_account")["editable"])
        self.assertTrue(self._row("company", "customs_transit_account")["editable"])

    def test_patch_refuses_field_with_own_screen(self):
        account = _account(self.company, "4000", "إيرادات المبيعات", ChartOfAccount.Kind.REVENUE)
        response = self.client.patch(
            URL, {"source": "accounting", "field": "unbilled_revenue_account", "account": account.pk}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        detail = response.json()["detail"]
        self.assertIn("دليل الحسابات", detail)
        self.assertIn("للعرض بس", detail)
        settings_row = AccountingSettings.objects.filter(company=self.company).first()
        self.assertTrue(settings_row is None or settings_row.unbilled_revenue_account_id is None)


class ControlAccountsSectionTests(TestCase):
    """حسابات المراقبة قسم مستقل وأول الشاشة — لا يقع في «عام»."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_control_section_is_first(self):
        sections = account_link_sections(self.company)
        self.assertEqual(sections[0]["key"], "control")
        self.assertEqual(sections[0]["label_ar"], "حسابات المراقبة (العملاء والموردين)")

    def test_control_fields_land_in_control_section(self):
        from accounting.account_links import _section_for

        self.assertEqual(_section_for("customer_control_account")[0], "control")
        self.assertEqual(_section_for("supplier_control_account")[0], "control")
        self.assertEqual(_section_for("unbilled_revenue_account")[0], "invoicing")
