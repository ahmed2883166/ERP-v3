"""اختبارات طرق الإهلاك الجديدة (متناقص/وحدات إنتاج) + انخفاض القيمة
+ إعادة التقييم + الجرد الفعلي."""
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import (
    effective_journal_lines, get_account, seed_default_chart,
)
from assets.models import Asset, AssetCategory
from assets.services import (
    complete_asset_count, count_summary, create_asset_count,
    depreciation_schedule, record_impairment, record_production,
    record_revaluation, run_monthly_depreciation, seed_asset_categories,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(
        name="شركة الاختبار", currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN,
        company=company, branch=branch)
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


class AssetMethodsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company, name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"))
        post_treasury_transaction(
            company=self.company, treasury_account=self.cash,
            kind="RECEIPT", amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1), description="تمويل")
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(
            company=self.company, code="equipment")

    def _asset(self, method="STRAIGHT_LINE", cost="120000", life=60,
               start=datetime.date(2026, 1, 1), **extra):
        from assets.services import (
            acquire_asset_cash, next_asset_code, resolve_asset_accounts,
        )

        accounts = resolve_asset_accounts(
            self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company, branch=self.branch, category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار", acquisition_date=start,
            depreciation_start_date=start, original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal("0"), useful_life_months=life,
            depreciation_method=method,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts[
                "accumulated_depreciation_account"],
            depreciation_expense_account=accounts[
                "depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
            **extra)
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_declining_balance_first_months(self):
        asset = self._asset(method="DECLINING_BALANCE",
                            declining_rate=Decimal("200"))
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        # الشهر الأول: 120000 × 2 / 60 = 4000.
        self.assertEqual(asset.accumulated_depreciation, Decimal("4000"))
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        asset.refresh_from_db()
        # الشهر الثاني: 116000 × 2 / 60 = 3866.67.
        self.assertEqual(asset.accumulated_depreciation,
                         Decimal("7866.67"))

    def test_declining_balance_schedule_shows_current_monthly(self):
        asset = self._asset(method="DECLINING_BALANCE",
                            declining_rate=Decimal("200"))
        schedule = depreciation_schedule(asset)
        self.assertEqual(
            Decimal(schedule["units"][0]["monthly_amount"]), Decimal("4000"))

    def test_units_of_production_from_actual_production(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION",
                            total_units=Decimal("100000"))
        # قسط الوحدة = 120000 / 100000 = 1.20.
        record_production(asset, units=Decimal("1000"),
                          production_date=datetime.date(2026, 1, 15),
                          user=self.user)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("1200"))
        record_production(asset, units=Decimal("500"),
                          production_date=datetime.date(2026, 2, 10),
                          user=self.user)
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("1800"))

    def test_units_of_production_no_production_no_charge(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION",
                            total_units=Decimal("100000"))
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("0"))

    def test_record_production_refused_for_straight_line(self):
        asset = self._asset()
        with self.assertRaises(ValueError):
            record_production(asset, units=Decimal("10"),
                              production_date=datetime.date(2026, 1, 15),
                              user=self.user)

    def test_impairment_posts_journal_and_reduces_nbv(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        # مجمع بعد شهر: 2000 — القيمة الدفترية 118000.
        self.assertEqual(asset.net_book_value, Decimal("118000"))
        record_impairment(asset, amount=Decimal("10000"),
                          event_date=datetime.date(2026, 1, 31),
                          user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("12000"))
        self.assertEqual(asset.net_book_value, Decimal("108000"))
        self.assertEqual(gl_balance(self.company, "6400"),
                         Decimal("12000"))  # مصروف الإهلاك: قسط + انخفاض

    def test_impairment_over_nbv_refused(self):
        asset = self._asset()
        with self.assertRaises(ValueError):
            record_impairment(asset, amount=Decimal("200000"),
                              event_date=datetime.date(2026, 1, 31),
                              user=self.user)

    def test_revaluation_up_uses_surplus_account(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        record_revaluation(asset, new_book_value=Decimal("130000"),
                           event_date=datetime.date(2026, 1, 31),
                           user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("130000"))
        # 3210 دائن 12000 (130000 − 118000).
        self.assertEqual(gl_balance(self.company, "3210"),
                         Decimal("-12000"))

    def test_revaluation_down_consumes_surplus_then_expense(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        record_revaluation(asset, new_book_value=Decimal("130000"),
                           event_date=datetime.date(2026, 1, 31),
                           user=self.user)
        record_revaluation(asset, new_book_value=Decimal("125000"),
                           event_date=datetime.date(2026, 2, 1),
                           user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("125000"))
        # الاحتياطي بقي 7000.
        self.assertEqual(gl_balance(self.company, "3210"),
                         Decimal("-7000"))
        # نقص آخر يتجاوز الاحتياطي: 7000 من الاحتياطي + 8000 مصروف.
        record_revaluation(asset, new_book_value=Decimal("110000"),
                           event_date=datetime.date(2026, 2, 2),
                           user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("110000"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "6400"),
                         Decimal("10000"))  # قسط 2000 + نقص 8000

    def test_revaluation_to_same_value_refused(self):
        asset = self._asset()
        with self.assertRaises(ValueError):
            record_revaluation(asset, new_book_value=Decimal("120000"),
                               event_date=datetime.date(2026, 1, 31),
                               user=self.user)

    def test_asset_count_report_only(self):
        asset1 = self._asset()
        asset2 = self._asset()
        before = gl_balance(self.company, "1400")
        count = create_asset_count(self.company, datetime.date(2026, 2, 1),
                                   user=self.user)
        self.assertEqual(count.lines.count(), 2)
        line = count.lines.get(asset=asset1)
        line.found = False
        line.save()
        summary = complete_asset_count(count, user=self.user)
        self.assertEqual(summary["missing"], 1)
        self.assertEqual(summary["missing_codes"], [asset1.code])
        # الجرد لا يرحّل قيودًا ولا يغيّر السجل.
        self.assertEqual(gl_balance(self.company, "1400"), before)
        asset1.refresh_from_db()
        self.assertEqual(asset1.status, Asset.Status.ACTIVE)

    def test_asset_count_endpoint(self):
        self._asset()
        resp = self.client.post("/api/assets/counts/", {
            "count_date": "2026-02-01"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)
        resp = self.client.post(
            f"/api/assets/counts/{resp.data['id']}/complete/", {},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["missing"], 0)

    def test_insurance_fields_saved(self):
        asset = self._asset(insurance_company="شركة التأمين",
                            insurance_policy_no="POL-1",
                            insurance_expiry=datetime.date(2026, 6, 1))
        self.assertEqual(asset.insurance_company, "شركة التأمين")
        self.assertEqual(asset.insurance_policy_no, "POL-1")
