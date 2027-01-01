"""اختبارات مركز التنبيهات والتقويم الضريبي — محسوبة عند القراءة."""

import datetime
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from accruals.services import record_accrual
from alerts.models import TaxFilingSetting
from alerts.services import collect_alerts, tax_due_periods
from core.cache_utils import alerts_cache_key, tax_periods_cache_key
from assets.models import Asset, AssetCategory
from assets.services import seed_asset_categories
from cheques.models import Cheque
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from custody.models import Custody
from hr.models import Employee
from hr.services import seed_company_hr_defaults
from modules.services import activate_core_modules, activate_activity
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, ProductBatch
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _employee(company, branch, code="E001"):
    return Employee.objects.create(
        company=company,
        code=code,
        full_name_ar="موظف اختبار",
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal("30000"),
        currency=company.currency,
    )


class AlertsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"
        self.today = datetime.date(2026, 12, 4)
        self.employee = _employee(self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )

    def _alerts(self, today=None, kind_prefix=None):
        """قائمة التنبيهات المسطحة من collect_alerts (شكلها الحقيقي:
        {as_of, total, counts, alerts}) — مع تصفية اختيارية ببادئة النوع."""
        data = collect_alerts(self.company, today=today or self.today)
        items = data["alerts"]
        if kind_prefix:
            items = [a for a in items if a["kind"].startswith(kind_prefix)]
        return items, data

    def test_no_alerts_on_fresh_company(self):
        items, data = self._alerts()
        self.assertEqual(data["total"], 0)
        self.assertEqual(items, [])
        self.assertEqual(data["counts"], {"danger": 0, "warning": 0, "info": 0})

    def test_overdue_accrual_alert(self):
        record_accrual(
            company=self.company,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("12000"),
            description="إيجار مستحق",
            due_date=self.today - datetime.timedelta(days=2),
            record_date=self.today - datetime.timedelta(days=10),
            created_by=self.user,
        )
        items, data = self._alerts(kind_prefix="accrual")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["severity"], "danger")
        self.assertIn("12000", str(items[0]["amount"]))

    def test_due_soon_accrual_is_warning(self):
        record_accrual(
            company=self.company,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("5000"),
            description="كهرباء",
            due_date=self.today + datetime.timedelta(days=3),
            record_date=self.today,
            created_by=self.user,
        )
        items, _ = self._alerts(kind_prefix="accrual")
        self.assertEqual(items[0]["severity"], "warning")

    def test_open_custody_alert(self):
        Custody.objects.create(
            company=self.company,
            employee=self.employee,
            amount=Decimal("3000"),
            issue_date=self.today,
            purpose="عهدة مشتريات",
            treasury_account=self.cash,
        )
        items, _ = self._alerts(kind_prefix="custody")
        self.assertEqual(len(items), 1)

    def test_old_open_custody_is_warning(self):
        Custody.objects.create(
            company=self.company,
            employee=self.employee,
            amount=Decimal("3000"),
            issue_date=self.today - datetime.timedelta(days=40),
            purpose="عهدة قديمة",
            treasury_account=self.cash,
        )
        items, _ = self._alerts(kind_prefix="custody")
        self.assertEqual(items[0]["severity"], "warning")

    def test_cheque_due_within_7_days(self):
        Cheque.objects.create(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="1001",
            bank_name="بنك",
            amount=Decimal("8000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=5),
            status=Cheque.Status.PENDING,
        )
        items, _ = self._alerts(kind_prefix="cheque")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["severity"], "warning")

    def test_unpaid_payroll_liability_alert(self):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="التزام مرتبات",
            lines=[
                {"account": get_account(self.company, "6000"), "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2200"), "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
        )
        items, _ = self._alerts(kind_prefix="payroll")
        self.assertEqual(len(items), 1)

    def test_credit_limit_over_alert(self):
        create_customer_with_opening(
            company=self.company, name="عميل", opening_balance=Decimal("5000"), credit_limit=Decimal("4000")
        )
        items, _ = self._alerts(kind_prefix="credit_limit")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["severity"], "danger")

    def test_asset_insurance_expiry_alert(self):
        from assets.services import next_asset_code, resolve_asset_accounts

        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).first()
        # الوراثة من الجذر (١٩ ديسمبر): فئة بلا حسابات ترفض تسجيل أصل، فتُربط هنا.
        if not category.asset_account_id:
            from accounting.services import get_account

            AssetCategory.objects.filter(pk=category.pk).update(
                asset_account=get_account(self.company, "1400"),
                accumulated_depreciation_account=get_account(self.company, "1410"),
                depreciation_expense_account=get_account(self.company, "6400"),
                disposal_gain_account=get_account(self.company, "4210"),
                disposal_loss_account=get_account(self.company, "6401"),
            )
            category.refresh_from_db()
        accounts = resolve_asset_accounts(self.company, category=category)
        Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="سيارة",
            acquisition_date=self.today,
            depreciation_start_date=self.today,
            original_cost=Decimal("100000"),
            base_cost=Decimal("100000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            insurance_expiry=self.today,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        items, _ = self._alerts(kind_prefix="insurance")
        self.assertEqual(len(items), 1)

    def test_tax_filing_due_soon_and_overdue(self):
        # شركة أُنشئت في سبتمبر حتى تظهر فترات أكتوبر/نوفمبر.
        from core.models import Company

        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        # الفترة 2026-11 تستحق 2026-12-15 (افتراضي شهري يوم 15).
        periods = tax_due_periods(self.company, datetime.date(2026, 12, 14))["periods"]
        by_key = {p["period_key"]: p for p in periods}
        self.assertEqual(by_key["2026-11"]["status"], "due_soon")
        periods = tax_due_periods(self.company, datetime.date(2026, 12, 16))["periods"]
        by_key = {p["period_key"]: p for p in periods}
        self.assertEqual(by_key["2026-11"]["status"], "overdue")
        items, data = self._alerts(datetime.date(2026, 12, 16), kind_prefix="tax_filing")
        self.assertTrue(any(item["severity"] == "danger" for item in items))

    def test_mark_filed_stops_alert(self):
        from core.models import Company

        Company.objects.filter(pk=self.company.pk).update(
            created_at=datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)
        )
        self.company.refresh_from_db()
        resp = self.client.post(
            f"/api/alerts/tax-settings/mark-filed/{self.qs}", {"period_key": "2026-11"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        periods = tax_due_periods(self.company, datetime.date(2026, 12, 16))["periods"]
        by_key = {p["period_key"]: p for p in periods}
        self.assertNotIn("2026-11", by_key)
        items, _ = self._alerts(datetime.date(2026, 12, 16), kind_prefix="tax_filing")
        self.assertFalse(any("2026-11" in item["title"] for item in items))

    def test_tax_settings_update(self):
        resp = self.client.put(
            f"/api/alerts/tax-settings/save/{self.qs}", {"frequency": "quarterly", "due_day": 20}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["frequency"], "quarterly")
        self.assertEqual(resp.data["due_day"], 20)

    def test_alerts_list_endpoint(self):
        resp = self.client.get(f"/api/alerts/list/{self.qs}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("total", resp.data)
        self.assertIn("alerts", resp.data)
        self.assertIn("counts", resp.data)

    def test_core_activation_does_not_drag_retail(self):
        # انحدار: مركز التنبيهات من النواة ولا يعتمد على نشاط اختياري،
        # فتفعيل النواة لا يسحب التجزئة لكل شركة (خطأ تقارير المرحلة 7).
        from modules.models import CompanyModule
        from modules.services import activate_core_modules, deactivate_module

        # setUp فعّل التجزئة؛ نلغيها أولًا لنختبر أن النواة وحدها لا تعيدها.
        # موديولات تعتمد على retail تُوقف قبله (حارس الاعتماديات في
        # deactivate_module)، والاختبار عن تفعيل النواة لا عن الإيقاف.
        from modules.models import CompanyModule as _CM

        for dependent in ("purchasing", "price_lists"):
            _CM.objects.filter(company=self.company, module__code=dependent).update(is_active=False)
        deactivate_module(self.company, "retail")
        activate_core_modules(self.company)
        self.assertFalse(
            CompanyModule.objects.filter(company=self.company, module__code="retail", is_active=True).exists()
        )
        self.assertTrue(
            CompanyModule.objects.filter(company=self.company, module__code="alerts", is_active=True).exists()
        )


class TaxSettingsCacheTests(TestCase):
    """تغيير إعداد التقويم أو حذفه يُبطل الفترات المخزّنة — لا فترات قديمة.

    الحفظ وتسجيل التقديم كانا يمسحان المخزّن، أما التعديل والحذف العاديان
    فكانا يتركان نسخة قديمة 300 ثانية يراها المستخدم بعد تغيير الإعداد.
    """

    def setUp(self):
        cache.clear()
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"

    def _periods(self):
        resp = self.client.get(f"/api/alerts/tax-settings/due-periods/{self.qs}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _cached(self):
        return cache.get(tax_periods_cache_key(self.company.pk))

    def test_update_clears_cached_periods(self):
        first = self._periods()
        self.assertEqual(first["setting"]["frequency"], "monthly")
        self.assertIsNotNone(self._cached())

        resp = self.client.patch(
            f"/api/alerts/tax-settings/{first['setting']['id']}/{self.qs}",
            {"frequency": "quarterly", "due_day": 20},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertIsNone(self._cached())
        after = self._periods()
        self.assertEqual(after["setting"]["frequency"], "quarterly")
        self.assertEqual(after["setting"]["due_day"], 20)

    def test_delete_clears_cached_periods(self):
        setting_id = self._periods()["setting"]["id"]
        resp = self.client.put(
            f"/api/alerts/tax-settings/save/{self.qs}", {"frequency": "annual", "due_day": 28}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # إعادة تخزين الفترات بالإعداد السنوي ثم حذف الإعداد.
        self.assertEqual(self._periods()["setting"]["frequency"], "annual")
        self.assertIsNotNone(self._cached())

        resp = self.client.delete(f"/api/alerts/tax-settings/{setting_id}/{self.qs}")
        self.assertEqual(resp.status_code, 204, resp.content)

        self.assertIsNone(self._cached())
        after = self._periods()
        self.assertEqual(after["setting"]["frequency"], "monthly")
        self.assertEqual(after["setting"]["due_day"], 15)


class TaxSettingsValidationTests(TestCase):
    def setUp(self):
        self.company, _, user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        self.url = "/api/alerts/tax-settings/"
        self.qs = f"?company={self.company.pk}"

    def test_duplicate_create_explains_how_to_edit_existing_calendar(self):
        first = self.client.post(f"{self.url}{self.qs}", {"due_day": 1}, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.data["due_day"], 1)

        second = self.client.post(f"{self.url}{self.qs}", {"due_day": 28}, format="json")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("عدّل الإعداد الحالي", second.data["detail"])
        self.assertEqual(TaxFilingSetting.objects.get(company=self.company).due_day, 1)

        saved = self.client.put(f"{self.url}save/{self.qs}", {"due_day": 28}, format="json")
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.data["id"], first.data["id"])
        self.assertEqual(saved.data["due_day"], 28)

    def test_invalid_due_day_on_create_or_save_does_not_create_default_row(self):
        for method, path in ((self.client.post, self.url), (self.client.put, f"{self.url}save/")):
            for day in (0, 29):
                with self.subTest(path=path, day=day):
                    response = method(f"{path}{self.qs}", {"due_day": day}, format="json")
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn("due_day", response.data)
                    self.assertFalse(TaxFilingSetting.objects.filter(company=self.company).exists())

    def test_invalid_due_day_on_update_keeps_existing_value(self):
        setting = TaxFilingSetting.objects.create(company=self.company, due_day=15)
        response = self.client.patch(f"{self.url}{setting.pk}/{self.qs}", {"due_day": 31}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("due_day", response.data)
        setting.refresh_from_db()
        self.assertEqual(setting.due_day, 15)


class BranchScopedAlertsTests(TestCase):
    """تنبيهات المستندات التابعة لفرع لا تظهر لفرع آخر (SM-05).

    قبل الإصلاح: collect_alerts(company) بلا فرع، والمفتاح المخزَّن
    للشركة وحدها — فمستخدم محدود بفرع يرى شيكات وعهدًا وتشغيلات كل
    الفروع، ثم تُخزَّن نتيجته وتُقدَّم لغيره.
    """

    def setUp(self):
        cache.clear()
        self.company, self.main, self.admin = make_company()
        self.second = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.today = datetime.date(2026, 12, 4)
        self.employee_main = _employee(self.company, self.main, code="E001")
        self.employee_second = _employee(self.company, self.second, code="E002")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        due = self.today + datetime.timedelta(days=5)
        Cheque.objects.create(
            company=self.company,
            branch=self.main,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="MAIN-1",
            bank_name="بنك",
            amount=Decimal("8000"),
            issue_date=self.today,
            due_date=due,
            status=Cheque.Status.PENDING,
        )
        Cheque.objects.create(
            company=self.company,
            branch=self.second,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="SECOND-1",
            bank_name="بنك",
            amount=Decimal("9000"),
            issue_date=self.today,
            due_date=due,
            status=Cheque.Status.PENDING,
        )
        Custody.objects.create(
            company=self.company,
            employee=self.employee_second,
            amount=Decimal("3000"),
            issue_date=self.today,
            purpose="عهدة فرع ثانٍ",
            treasury_account=self.cash,
        )
        product = Product.objects.create(company=self.company, name="صنف", sku="P001")
        ProductBatch.objects.create(
            company=self.company,
            branch=self.second,
            product=product,
            batch_number="B-SECOND",
            quantity=Decimal("5"),
            expiry_date=self.today + datetime.timedelta(days=10),
        )
        self._asset(self.main, "أصل الفرع الرئيسي")
        self._asset(self.second, "أصل الفرع الثاني")
        self.client = APIClient()

    def _asset(self, branch, name):
        from assets.services import next_asset_code, resolve_asset_accounts

        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).first()
        # الوراثة من الجذر (١٩ ديسمبر): فئة بلا حسابات ترفض تسجيل أصل، فتُربط هنا.
        if not category.asset_account_id:
            from accounting.services import get_account

            AssetCategory.objects.filter(pk=category.pk).update(
                asset_account=get_account(self.company, "1400"),
                accumulated_depreciation_account=get_account(self.company, "1410"),
                depreciation_expense_account=get_account(self.company, "6400"),
                disposal_gain_account=get_account(self.company, "4210"),
                disposal_loss_account=get_account(self.company, "6401"),
            )
            category.refresh_from_db()
        accounts = resolve_asset_accounts(self.company, category=category)
        Asset.objects.create(
            company=self.company,
            branch=branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar=name,
            acquisition_date=self.today,
            depreciation_start_date=self.today,
            original_cost=Decimal("100000"),
            base_cost=Decimal("100000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            insurance_expiry=self.today,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )

    def _branch_user(self, branch, username, role_name="accountant"):
        """مستخدم محدود بفرع: دوره عام للشركة (بلا فرع) لكنه يعمل في فرع واحد."""
        user = User.objects.create_user(
            username=username, password="x123456", role=User.Role.VIEWER, company=self.company, branch=branch
        )
        assign_role(user, seed_default_roles(self.company)[role_name], self.company)
        return user

    def _titles(self, branch=None):
        data = collect_alerts(self.company, branch, today=self.today)
        return [a["title"] for a in data["alerts"]]

    def test_collect_alerts_filters_documents_by_branch(self):
        main_titles = " ".join(self._titles(self.main))
        second_titles = " ".join(self._titles(self.second))
        self.assertIn("MAIN-1", main_titles)
        self.assertNotIn("SECOND-1", main_titles)
        self.assertIn("SECOND-1", second_titles)
        self.assertNotIn("MAIN-1", second_titles)
        # عهدة الموظف في الفرع الثاني، وتشغيلة الفرع الثاني.
        self.assertIn("عهدة مفتوحة", second_titles)
        self.assertNotIn("عهدة مفتوحة", main_titles)
        self.assertIn("B-SECOND", second_titles)
        self.assertNotIn("B-SECOND", main_titles)
        # تأمين الأصول: كل فرع يرى أصله وحده.
        self.assertIn("أصل الفرع الرئيسي", main_titles)
        self.assertNotIn("أصل الفرع الثاني", main_titles)
        self.assertIn("أصل الفرع الثاني", second_titles)
        self.assertNotIn("أصل الفرع الرئيسي", second_titles)

    def test_branch_none_still_returns_every_branch(self):
        titles = " ".join(self._titles(None))
        for expected in ("MAIN-1", "SECOND-1", "B-SECOND", "أصل الفرع الرئيسي", "أصل الفرع الثاني"):
            self.assertIn(expected, titles)

    def test_branch_limited_user_gets_only_own_branch(self):
        self.client.force_authenticate(user=self._branch_user(self.second, "second_user"))
        res = self.client.get("/api/alerts/list/")
        self.assertEqual(res.status_code, 200, res.data)
        titles = " ".join(a["title"] for a in res.data["alerts"])
        self.assertIn("SECOND-1", titles)
        self.assertIn("B-SECOND", titles)
        self.assertNotIn("MAIN-1", titles)
        self.assertNotIn("أصل الفرع الرئيسي", titles)

    def test_cache_key_is_per_branch(self):
        self.assertNotEqual(alerts_cache_key(self.company.pk), alerts_cache_key(self.company.pk, self.second.pk))
        self.assertEqual(alerts_cache_key(self.company.pk, None), alerts_cache_key(self.company.pk))

    def test_default_scope_for_all_branches_holder_is_own_branch(self):
        """مدير الشركة بلا اختيار صريح يرى فرعه هو — «كل الفروع» بطلب صريح."""
        self.client.force_authenticate(user=self.admin)
        titles = " ".join(a["title"] for a in self.client.get("/api/alerts/list/").data["alerts"])
        self.assertIn("MAIN-1", titles)
        self.assertNotIn("SECOND-1", titles)
        titles = " ".join(a["title"] for a in self.client.get("/api/alerts/list/?branch=all").data["alerts"])
        self.assertIn("MAIN-1", titles)
        self.assertIn("SECOND-1", titles)

    def test_cache_does_not_serve_one_branch_to_another(self):
        """«كل الفروع» أولًا ثم فرع، ثم الفرع الرئيسي، ثم «كل الفروع» ثانية."""
        self.client.force_authenticate(user=self.admin)
        admin_titles = " ".join(a["title"] for a in self.client.get("/api/alerts/list/?branch=all").data["alerts"])
        self.assertIn("MAIN-1", admin_titles)
        self.assertIn("SECOND-1", admin_titles)

        self.client.force_authenticate(user=self._branch_user(self.second, "second_user2"))
        second_titles = " ".join(a["title"] for a in self.client.get("/api/alerts/list/").data["alerts"])
        self.assertIn("SECOND-1", second_titles)
        self.assertNotIn("MAIN-1", second_titles)

        self.client.force_authenticate(user=self._branch_user(self.main, "main_user"))
        main_titles = " ".join(a["title"] for a in self.client.get("/api/alerts/list/").data["alerts"])
        self.assertIn("MAIN-1", main_titles)
        self.assertNotIn("SECOND-1", main_titles)

        # والعودة لمدير «كل الفروع»: مخزَّن الفرعين لم يلوّث نطاقه.
        self.client.force_authenticate(user=self.admin)
        admin_again = " ".join(a["title"] for a in self.client.get("/api/alerts/list/?branch=all").data["alerts"])
        self.assertIn("MAIN-1", admin_again)
        self.assertIn("SECOND-1", admin_again)

    def test_user_without_branch_and_without_all_branches_is_denied(self):
        user = User.objects.create_user(
            username="nobranch", password="x123456", role=User.Role.VIEWER, company=self.company, branch=None
        )
        assign_role(user, seed_default_roles(self.company)["accountant"], self.company)
        self.client.force_authenticate(user=user)
        res = self.client.get("/api/alerts/list/")
        self.assertEqual(res.status_code, 403, res.data)
