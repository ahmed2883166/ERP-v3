"""اختبارات الأصول الثابتة (المرحلة 5): السجل، الاقتناء نقدًا وفاتورة،
الإهلاك الشهري، الاستبعاد بربح/خسارة، استبدال المكونات، التقارير، الصلاحيات.

كل الأرقام محسوبة يدويًا: قسط الشهر الكامل = (التكلفة − التخريدية) / العمر،
والجزئي تناسب أيام الشهر الفعلية.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import (
    effective_journal_lines,
    get_account,
    seed_default_chart,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules, activate_module
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from assets.models import (
    Asset,
    AssetCategory,
    AssetComponent,
    AssetDepreciation,
    AssetReplacement,
)
from assets.services import seed_asset_categories

# أكواد حسابات الفئة الخمسة التي تربطها التستات على فئات الجذر — مفيش
# حساب افتراضي مكتوب في الكود، فالفئات الفرعية ترث من الجذر.
ASSET_CATEGORY_ACCOUNT_CODES = {
    "asset_account": "1400",
    "accumulated_depreciation_account": "1410",
    "depreciation_expense_account": "6400",
    "disposal_gain_account": "4210",
    "disposal_loss_account": "6401",
}


# «اليوم» في اختبارات الأصول: وقت مجمّد واحد تُشتق منه تواريخ الاقتناء
# والتمويل والإهلاك بإزاحات نسبية، فيبقى حارس «لا إهلاك لشهر لم يبدأ»
# (بند 4/4) مختبَرًا وتواريخ الاختبارات متسقة معه.
FROZEN_NOW = datetime.datetime(2027, 3, 1, 9, 0, tzinfo=datetime.timezone.utc)


def _months_before(day, months):
    """أول يوم من الشهر قبل ``day`` بـ``months`` أشهر — إزاحة نسبية من FROZEN_NOW."""
    year, month = day.year, day.month - months
    while month <= 0:
        month += 12
        year -= 1
    return day.replace(year=year, month=month, day=1)


ACQUISITION_DATE = _months_before(FROZEN_NOW.date(), 2)


def make_company(username="admin"):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    # عكس فاتورة اقتناء الأصل يمر بمسار purchasing، وبوابة الوحدة
    # المعطلة ترفضه 403 إن لم تكن مفعّلة (ليست من النواة).
    activate_module(company, "purchasing")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_user(company, branch, username, role_name, roles):
    user = User.objects.create_user(username=username, password="x", role=User.Role.HR, company=company, branch=branch)
    assign_role(user, roles[role_name], company, branch)
    return user


def gl_balance(company, code):
    """رصيد حساب (مدين − دائن) من القيود الفعّالة (مرحّلة + معكوسة)."""
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


# ساعة المشروع المثبَّتة: تواريخ الـfixtures (اقتناء 2027-01، إهلاك 2027-01/02)
# ماضية بالنسبة لها، فيعمل حارس «لا إهلاك لشهر لم يبدأ» (بند 4/4) بلا كسر
# الاختبارات — نفس أسلوب بقية ملفات الأصول.
@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class AssetsTestBase(TestCase):
    def setUp(self):
        # ساعة مجمّدة: كل تواريخ الـfixtures (اقتناء، تمويل، تشغيل إهلاك)
        # ماضية بالنسبة لها، فيعمل حارس الشهر المستقبلي بلا كسر الاختبارات.
        clock = mock.patch("django.utils.timezone.now", return_value=FROZEN_NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.company, self.branch, self.user, self.roles = make_company()
        # معتمِد غير المنشئ (فصل الأدوار مفعّل افتراضيًا).
        self.approver = make_user(self.company, self.branch, "approver", "accountant", self.roles)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")
        seed_asset_categories(self.company)
        # مفيش حساب افتراضي مكتوب في الكود: حسابات الفئات تُربط هنا على
        # فئات الجذر، والفئات الفرعية ترثها من الشجرة.
        for category in AssetCategory.objects.filter(company=self.company, parent__isnull=True):
            for field, code in ASSET_CATEGORY_ACCOUNT_CODES.items():
                setattr(category, field, get_account(self.company, code))
            category.save()

    def _fund(self, account, amount="500000"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            transaction_date=ACQUISITION_DATE,
            description="تمويل",
            created_by=self.user,
        )

    def _category(self, code="equipment"):
        from assets.models import AssetCategory

        return AssetCategory.objects.get(company=self.company, code=code)

    def _create_asset(
        self,
        cost="120000",
        life=12,
        salvage="0",
        components=None,
        acquisition_date=str(ACQUISITION_DATE),
        category="equipment",
    ):
        payload = {
            "branch": self.branch.id,
            "category": self._category(category).id,
            "acquisition_date": acquisition_date,
            "original_cost": cost,
            "salvage_value": salvage,
            "useful_life_months": life,
        }
        if components:
            payload["components_data"] = components
        resp = self.client.post(f"/api/assets/assets/?company={self.company.id}", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _acquire_cash(self, asset_id, treasury_account=None):
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/acquire_cash/?company={self.company.id}",
            {"treasury_account": (treasury_account or self.cash).id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _asset(self, asset_id):
        return Asset.objects.get(pk=asset_id)

    def _run(self, year=ACQUISITION_DATE.year, month=ACQUISITION_DATE.month):
        resp = self.client.post(
            f"/api/assets/depreciation-runs/?company={self.company.id}", {"year": year, "month": month}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data


class RegisterTests(AssetsTestBase):
    def test_categories_seeded_and_asset_created_with_default_accounts(self):
        resp = self.client.get(f"/api/assets/categories/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        codes = {c["code"] for c in resp.data["results"]}
        self.assertTrue({"land", "building", "vehicle", "equipment"}.issubset(codes))
        data = self._create_asset()
        self.assertEqual(data["code"], "AST-00001")
        self.assertFalse(data["is_acquired"])
        asset = self._asset(data["id"])
        self.assertEqual(asset.asset_account.code, "1400")
        self.assertEqual(asset.accumulated_depreciation_account.code, "1410")
        self.assertEqual(asset.depreciation_expense_account.code, "6400")
        self.assertEqual(asset.disposal_gain_account.code, "4210")
        self.assertEqual(asset.disposal_loss_account.code, "6401")
        self.assertEqual(asset.base_cost, Decimal("120000"))

    def test_components_sum_must_not_exceed_cost(self):
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category().id,
                "acquisition_date": "2027-01-01",
                "original_cost": "100000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "components_data": [
                    {"code": "C1", "name_ar": "م1", "original_cost": "80000", "useful_life_months": 12},
                    {"code": "C2", "name_ar": "م2", "original_cost": "50000", "useful_life_months": 12},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_asset_with_components_splits_base_cost(self):
        data = self._create_asset(
            cost="120000",
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "80000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        asset = self._asset(data["id"])
        self.assertEqual(asset.base_cost, Decimal("0"))
        self.assertEqual(asset.original_cost, Decimal("120000"))
        asset.check_cost_consistent()


class AcquisitionTests(AssetsTestBase):
    def test_acquire_cash_from_cash_account(self):
        self._fund(self.cash, "200000")
        data = self._create_asset()
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        self.assertTrue(asset.is_acquired)
        self.assertEqual(asset.acquisition_source, "CASH")
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("80000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("80000"))
        self.assertIsNotNone(asset.acquisition_treasury_transaction_id)

    def test_acquire_cash_from_bank_account_not_bank_only(self):
        # الاقتناء يقبل أي حساب خزينة نشط — بنك هنا لا صندوق.
        self._fund(self.bank, "200000")
        data = self._create_asset()
        self._acquire_cash(data["id"], treasury_account=self.bank)
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("80000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))

    def test_acquire_cash_insufficient_balance_requires_confirmation(self):
        # نقص الرصيد صار تحذير رصيد سالب بكود منظّم (409) لا رفضًا صامتًا:
        # الاقتناء يمر على post_treasury_transaction، وبلا تأكيد صريح لا يُرحَّل شيء.
        self._fund(self.cash, "1000")
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_cash/?company={self.company.id}",
            {"treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertFalse(self._asset(data["id"]).is_acquired)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))

    def test_acquire_twice_rejected(self):
        self._fund(self.cash)
        data = self._create_asset()
        self._acquire_cash(data["id"])
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_cash/?company={self.company.id}",
            {"treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_acquire_via_supplier_invoice_posts_ap(self):
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_invoice/?company={self.company.id}",
            {"supplier": self.supplier.id, "amount": "120000", "invoice_date": "2027-01-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["invoice"])
        self.assertEqual(invoice.status, "POSTED")
        self.assertEqual(invoice.asset_id, data["id"])
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-120000"))
        self.assertTrue(self._asset(data["id"]).is_acquired)

    def test_second_invoice_on_same_asset_allowed(self):
        # تصحيح خلل التطبيق القديم: OneToOne منعت فاتورة ثانية لنفس الأصل.
        data = self._create_asset()
        for amount in ("80000", "40000"):
            resp = self.client.post(
                f"/api/assets/assets/{data['id']}/acquire_invoice/?company={self.company.id}",
                {"supplier": self.supplier.id, "amount": amount, "invoice_date": "2027-01-01"},
                format="json",
            )
            self.assertEqual(resp.status_code, 200, resp.content)
        invoices = PurchaseInvoice.objects.filter(asset_id=data["id"])
        self.assertEqual(invoices.count(), 2)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-120000"))
        asset = self._asset(data["id"])
        self.assertTrue(asset.is_acquired)

    def test_reverse_acquisition_invoice_blocked_after_depreciation(self):
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_invoice/?company={self.company.id}",
            {"supplier": self.supplier.id, "amount": "120000", "invoice_date": "2027-01-01"},
            format="json",
        )
        invoice_id = resp.data["invoice"]
        self._run(2027, 1)
        resp = self.client.post(
            f"/api/purchasing/invoices/{invoice_id}/reverse/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(resp.status_code, 400)

    def test_reverse_acquisition_invoice_before_depreciation_unacquires(self):
        data = self._create_asset()
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/acquire_invoice/?company={self.company.id}",
            {"supplier": self.supplier.id, "amount": "120000", "invoice_date": "2027-01-01"},
            format="json",
        )
        invoice_id = resp.data["invoice"]
        resp = self.client.post(
            f"/api/purchasing/invoices/{invoice_id}/reverse/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertFalse(self._asset(data["id"]).is_acquired)
        # اتفاق الأرصدة بعد إصلاح العكس: قيد الفاتورة الأصلي يبقى داخلًا
        # في الأرصدة وقيد العكس يلغيه — الأصول الثابتة 0 والموردون 0
        # (قبل الإصلاح كان 1400 يظهر −120000).
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0"))
        original = PurchaseInvoice.objects.get(pk=invoice_id).journal_entry
        self.assertEqual(original.status, "REVERSED")


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class DepreciationTests(AssetsTestBase):
    def _acquired(self, **kwargs):
        data = self._create_asset(**kwargs)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return data["id"]

    def test_monthly_run_posts_straight_line(self):
        asset_id = self._acquired()
        result = self._run(2027, 1)
        self.assertEqual(result["assets_posted"], 1)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-10000"))
        row = AssetDepreciation.objects.get(asset_id=asset_id)
        self.assertEqual(row.amount, Decimal("10000"))
        self.assertEqual(str(row.period_date), "2027-01-31")
        self.assertFalse(row.is_partial)

    def test_monthly_run_idempotent(self):
        asset_id = self._acquired()
        self._run(2027, 1)
        result = self._run(2027, 1)
        self.assertEqual(result["assets_posted"], 0)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("0"))
        self.assertEqual(AssetDepreciation.objects.filter(asset_id=asset_id).count(), 1)

    def test_monthly_run_second_month_accumulates(self):
        asset_id = self._acquired()
        self._run(2027, 1)
        self._run(2027, 2)
        asset = self._asset(asset_id)
        self.assertEqual(asset.accumulated_depreciation, Decimal("20000"))
        self.assertEqual(asset.net_book_value, Decimal("100000"))

    def test_mid_month_acquisition_prorated(self):
        asset_id = self._acquired(acquisition_date="2027-01-15")
        self._run(2027, 1)
        # 17 يومًا من 31: 10000 × 17/31 = 5483.87
        row = AssetDepreciation.objects.get(asset_id=asset_id)
        self.assertEqual(row.amount, Decimal("5483.87"))

    def test_fully_depreciated_asset_skipped(self):
        asset_id = self._acquired(cost="10000", life=1)
        self._run(2027, 1)
        result = self._run(2027, 2)
        self.assertEqual(result["assets_posted"], 0)
        self.assertEqual(self._asset(asset_id).net_book_value, Decimal("0"))

    def test_run_after_component_disposal_posts_remaining_units_only(self):
        # جزئي المكوّن أ حتى 10 فبراير، ثم تشغيل فبراير: يرحّل شهر ب
        # الكامل (5000) فقط، ولا يعيد احتساب أ أو يضاعف جزئيه.
        asset_id = self._acquired(
            components=[
                {"code": "A", "name_ar": "أ", "original_cost": "60000", "useful_life_months": 12},
                {"code": "B", "name_ar": "ب", "original_cost": "60000", "useful_life_months": 12},
            ]
        )
        self._run(2027, 1)
        comp_a = AssetComponent.objects.get(asset_id=asset_id, code="A")
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose_component/?company={self.company.id}",
            {"component": comp_a.id, "disposal_date": "2027-02-10", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        result = self._run(2027, 2)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("5000"))
        rows = AssetDepreciation.objects.filter(asset_id=asset_id, component=comp_a)
        self.assertEqual(rows.count(), 2)  # يناير الكامل + جزئي فبراير فقط

    def test_run_after_replacement_prorates_new_component(self):
        # استبدال المحرك 15 فبراير بمحرك 70000/12 شهرًا: تشغيل فبراير
        # يرحّل للهيكل شهرًا كاملًا (3333.33) وللمحرك الجديد 16–28
        # (5833.33 × 13/28 = 2708.33) — الإجمالي 6041.66.
        # item 5/6: replacement day is not depreciated twice
        from assets.services import replace_component

        asset_id = self._acquired(
            cost="100000",
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "60000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        self._run(2027, 1)
        asset = self._asset(asset_id)
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        replace_component(
            asset,
            old,
            replacement_date=datetime.date(2027, 2, 15),
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="70000",
            new_life_months=12,
            purchase_source="CASH",
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        result = self._run(2027, 2)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("6041.66"))

    def test_schedule_projection(self):
        asset_id = self._acquired()
        resp = self.client.get(f"/api/assets/assets/{asset_id}/schedule/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        unit = resp.data["units"][0]
        self.assertEqual(Decimal(unit["monthly_amount"]), Decimal("10000"))
        self.assertEqual(len(unit["projection"]), 12)
        total = sum((Decimal(p["amount"]) for p in unit["projection"]), Decimal("0"))
        self.assertEqual(total, Decimal("120000"))
        self._run(2027, 1)
        resp = self.client.get(f"/api/assets/assets/{asset_id}/schedule/?company={self.company.id}")
        self.assertEqual(len(resp.data["units"][0]["projection"]), 11)


class DisposalTests(AssetsTestBase):
    def _acquired(self, **kwargs):
        data = self._create_asset(**kwargs)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return data["id"]

    def _dispose(self, asset_id, **payload):
        return self.client.post(
            f"/api/assets/assets/{asset_id}/dispose/?company={self.company.id}", payload, format="json"
        )

    def test_disposal_with_loss_posts_partial_first(self):
        asset_id = self._acquired()
        self._run(2027, 1)
        resp = self._dispose(asset_id, disposal_date="2027-02-10", proceeds="0")
        self.assertEqual(resp.status_code, 200, resp.content)
        # جزئي فبراير: 10000 × 10/28 = 3571.43؛ مجمع 13571.43؛ خسارة 106428.57
        self.assertEqual(Decimal(resp.data["accumulated_depreciation"]), Decimal("13571.43"))
        self.assertEqual(Decimal(resp.data["loss"]), Decimal("106428.57"))
        self.assertEqual(Decimal(resp.data["gain"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "6401"), Decimal("106428.57"))
        asset = self._asset(asset_id)
        self.assertEqual(asset.status, "DISPOSED")

    # استبعاد 2027-03-05 بعد «اليوم» المثبّت في القاعدة (2027-03-01):
    # التثبيت على مستوى الدالة يتقدّم على تثبيت القاعدة.
    @override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
    def test_disposal_with_gain_and_cash_receipt(self):
        asset_id = self._acquired()
        self._run(2027, 1)
        self._run(2027, 2)
        resp = self._dispose(asset_id, disposal_date="2027-03-05", proceeds="115000", treasury_account=self.cash.id)
        self.assertEqual(resp.status_code, 200, resp.content)
        # جزئي مارس: 10000 × 5/31 = 1612.90؛ مجمع 21612.90؛
        # دفترية 98387.10؛ ربح 16612.90
        self.assertEqual(Decimal(resp.data["accumulated_depreciation"]), Decimal("21612.90"))
        self.assertEqual(Decimal(resp.data["gain"]), Decimal("16612.90"))
        self.assertEqual(gl_balance(self.company, "4210"), Decimal("-16612.90"))
        self.cash.refresh_from_db()
        # 500000 تمويل − 120000 اقتناء + 115000 متحصلات = 495000
        self.assertEqual(self.cash.current_balance, Decimal("495000"))

    def test_disposal_before_depreciation_start_rejected(self):
        asset_id = self._acquired()
        resp = self._dispose(asset_id, disposal_date="2026-12-31", proceeds="0")
        self.assertEqual(resp.status_code, 400)

    def test_second_disposal_same_month_posts_its_partial(self):
        # تصحيح خلل التطبيق القديم: كان تاريخ آخر إهلاك يُحسب على مستوى
        # الأصل كله، فالاستبعاد الثاني في الشهر نفسه كان يُحسب جزئيه من
        # تاريخ جزئي الأول فينقص. هنا كل وحدة تُحسب من آخر قسط خاص بها:
        # جزئي ب يغطي 1–20 فبراير كاملة (3571.43) لا 11–20 فقط.
        asset_id = self._acquired(
            components=[
                {"code": "A", "name_ar": "أ", "original_cost": "60000", "useful_life_months": 12},
                {"code": "B", "name_ar": "ب", "original_cost": "60000", "useful_life_months": 12},
            ]
        )
        self._run(2027, 1)
        comp_a = AssetComponent.objects.get(asset_id=asset_id, code="A")
        comp_b = AssetComponent.objects.get(asset_id=asset_id, code="B")
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose_component/?company={self.company.id}",
            {"component": comp_a.id, "disposal_date": "2027-02-10", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # جزئي أ: 5000 × 10/28 = 1785.71
        self.assertEqual(Decimal(resp.data["accumulated_depreciation"]), Decimal("6785.71"))
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose_component/?company={self.company.id}",
            {"component": comp_b.id, "disposal_date": "2027-02-20", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # جزئي ب: 5000 × 20/28 = 3571.43 (من 1 فبراير لا من 10 فبراير —
        # وحدته لم يُرحّل لها جزئي بعد)؛ مجمعه 8571.43
        self.assertEqual(Decimal(resp.data["accumulated_depreciation"]), Decimal("8571.43"))
        partials = AssetDepreciation.objects.filter(asset_id=asset_id, is_partial=True)
        self.assertEqual(partials.count(), 2)

    def test_component_disposal_keeps_asset_cost_consistent(self):
        asset_id = self._acquired(
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "80000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ]
        )
        self._run(2027, 1)
        comp = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose_component/?company={self.company.id}",
            {"component": comp.id, "disposal_date": "2027-02-10", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        asset = self._asset(asset_id)
        self.assertEqual(asset.original_cost, Decimal("40000"))
        asset.check_cost_consistent()
        # دفتر الأستاذ يطابق السجل: رصيد 1400 = 40000
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("40000"))

    def test_disposal_history_report(self):
        asset_id = self._acquired()
        self._dispose(asset_id, disposal_date="2027-02-10", proceeds="0")
        resp = self.client.get(f"/api/assets/disposals/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["asset"], asset_id)


class ReplacementTests(AssetsTestBase):
    def _acquired_with_engine(self, engine_cost="60000"):
        data = self._create_asset(
            cost="100000",
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": engine_cost, "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return data["id"]

    def _replace(self, asset_id, **payload):
        return self.client.post(
            f"/api/assets/assets/{asset_id}/replace_component/?company={self.company.id}", payload, format="json"
        )

    def test_replacement_cash_posts_purchase_and_retirement(self):
        asset_id = self._acquired_with_engine()
        self._run(2027, 1)
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self._replace(
            asset_id,
            old_component=old.id,
            replacement_date="2027-02-15",
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="70000",
            new_life_months=12,
            purchase_source="CASH",
            treasury_account=self.cash.id,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # جزئي القديم: 5000 × 15/28 = 2678.57؛ مجمعه 7678.57
        # شراء: مدين 1400 ‏70000 / دائن صندوق؛ تقاعد: مدين 1410 ‏7678.57
        # + مدين خسارة 52321.43 / دائن 1400 ‏60000
        asset = self._asset(asset_id)
        self.assertEqual(asset.original_cost, Decimal("110000"))
        asset.check_cost_consistent()
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-3333.33"))
        new = AssetComponent.objects.get(asset_id=asset_id, code="ENG2")
        self.assertEqual(new.original_cost, Decimal("70000"))
        old.refresh_from_db()
        self.assertEqual(old.status, "REPLACED")
        replacement = AssetReplacement.objects.get(asset_id=asset_id)
        self.assertIsNotNone(replacement.purchase_journal_id)
        self.assertIsNotNone(replacement.retirement_journal_id)

    def test_replacement_supplier_invoice(self):
        asset_id = self._acquired_with_engine()
        self._run(2027, 1)
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self._replace(
            asset_id,
            old_component=old.id,
            replacement_date="2027-02-15",
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="70000",
            new_life_months=12,
            purchase_source="SUPPLIER_INVOICE",
            supplier=self.supplier.id,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        replacement = AssetReplacement.objects.get(asset_id=asset_id)
        self.assertIsNotNone(replacement.supplier_invoice_id)
        invoice = replacement.supplier_invoice
        self.assertEqual(invoice.status, "POSTED")
        self.assertEqual(invoice.asset_id, asset_id)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-70000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))

    def test_replacement_warranty_requires_explicit_valuation(self):
        asset_id = self._acquired_with_engine()
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self._replace(
            asset_id,
            old_component=old.id,
            replacement_date="2027-02-15",
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="0",
            new_life_months=12,
            purchase_source="WARRANTY",
            is_warranty=True,
        )
        self.assertEqual(resp.status_code, 400)
        old.refresh_from_db()
        self.assertEqual(old.status, "ACTIVE")

    def test_replacement_warranty_with_valuation_posts_revenue(self):
        asset_id = self._acquired_with_engine()
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self._replace(
            asset_id,
            old_component=old.id,
            replacement_date="2027-02-15",
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="0",
            new_life_months=12,
            purchase_source="WARRANTY",
            is_warranty=True,
            valuation_amount="30000",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        new = AssetComponent.objects.get(asset_id=asset_id, code="ENG2")
        self.assertEqual(new.original_cost, Decimal("30000"))
        # قيد شراء الضمان: مدين 1400 ‏30000 / دائن إيرادات أخرى 4200 ‏30000
        # (رصيد 4200 الإجمالي يشمل تمويل الصندوق في الاختبار فلا يُقاس به).
        replacement = AssetReplacement.objects.get(asset_id=asset_id)
        credit_4200 = replacement.purchase_journal.lines.filter(account__code="4200").first()
        self.assertIsNotNone(credit_4200)
        self.assertEqual(credit_4200.credit, Decimal("30000"))
        self.assertEqual(self._asset(asset_id).original_cost, Decimal("70000"))

    def test_replacement_cash_insufficient_balance_requires_confirmation(self):
        asset_id = self._acquired_with_engine()
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        # الرصيد بعد الاقتناء 400000 — اطلب تكلفة تفوقه.
        resp = self._replace(
            asset_id,
            old_component=old.id,
            replacement_date="2027-02-15",
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost="999999",
            new_life_months=12,
            purchase_source="CASH",
            treasury_account=self.cash.id,
        )
        # شراء المكوّن البديل نقدًا صار يمر على post_treasury_transaction:
        # نقص الرصيد تحذير بكود التأكيد (409) بدل رفض 400.
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        old.refresh_from_db()
        self.assertEqual(old.status, "ACTIVE")
        self.assertEqual(self._asset(asset_id).original_cost, Decimal("100000"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class ReportPermissionTests(AssetsTestBase):
    def test_register_report_totals(self):
        data = self._create_asset()
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        self._run(2027, 1)
        resp = self.client.get(f"/api/assets/reports/register/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Decimal(resp.data["totals"]["cost"]), Decimal("120000"))
        self.assertEqual(Decimal(resp.data["totals"]["accumulated"]), Decimal("10000"))
        self.assertEqual(Decimal(resp.data["totals"]["net_book_value"]), Decimal("110000"))

    def test_viewer_cannot_post_but_can_read(self):
        viewer = make_user(self.company, self.branch, "viewer1", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.get(f"/api/assets/assets/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        resp = client.post(
            f"/api/assets/depreciation-runs/?company={self.company.id}", {"year": 2027, "month": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 403)

    def test_accountant_can_run_depreciation(self):
        accountant = make_user(self.company, self.branch, "acc1", "accountant", self.roles)
        client = APIClient()
        client.force_authenticate(user=accountant)
        resp = client.post(
            f"/api/assets/depreciation-runs/?company={self.company.id}", {"year": 2027, "month": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 200)

    def test_depreciation_run_rejects_year_and_month_out_of_range(self):
        accountant = make_user(self.company, self.branch, "acc2", "accountant", self.roles)
        client = APIClient()
        client.force_authenticate(user=accountant)
        url = f"/api/assets/depreciation-runs/?company={self.company.id}"
        resp = client.post(url, {"year": 1800, "month": 1}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("السنة", str(resp.data))
        resp = client.post(url, {"year": 0, "month": 1}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("السنة", str(resp.data))
        resp = client.post(url, {"year": 2027, "month": 13}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("الشهر", str(resp.data))
        resp = client.post(url, {"year": 2027, "month": 0}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("الشهر", str(resp.data))

    def test_assets_module_active_for_new_company(self):
        from modules.services import get_active_modules

        codes = {m.code for m in get_active_modules(self.company)}
        self.assertIn("assets", codes)
