"""إهلاك الفترة ومطابقة 1400/1410: الإجمالي = مجموع الصفوف، والمطابقة تُعرض.

القرار المعتمد: الفرق يُعرض ولا يُسوّى — فالتست يتحقق أن الفرق صفر في حالة
سليمة، وأنه يظهر بالرقم الصحيح (بلا أي كتابة) عند قيد مباشر على 1410.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_account, get_or_create_account, post_journal
from assets.models import Asset, AssetCategory
from assets.services import run_monthly_depreciation, seed_asset_categories
from core.services import create_fiscal_year
from reports.services import period_depreciation
from reports.tests import make_company

ACCOUNT_FIELDS = (
    ("asset_account", "1400"),
    ("accumulated_depreciation_account", "1410"),
    ("depreciation_expense_account", "6400"),
    ("disposal_gain_account", "4210"),
    ("disposal_loss_account", "6401"),
)


class PeriodDepreciationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        seed_asset_categories(self.company)
        for category in AssetCategory.objects.filter(company=self.company, parent__isnull=True):
            for field, code in ACCOUNT_FIELDS:
                setattr(category, field, get_account(self.company, code))
            category.save()
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.asset = self._asset("A-1", "1200")
        run_monthly_depreciation(self.company, 2026, 10, user=self.user)
        run_monthly_depreciation(self.company, 2026, 11, user=self.user)

    def _asset(self, code, cost):
        # قيد الاقتناء شرط أهلية الإهلاك (acquisition_journal) — وهو نفسه
        # ما يجعل 1400 في الدفتر يساوي تكلفة السجل.
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 10, 1),
            description=f"اقتناء {code}",
            lines=[
                {"account": get_account(self.company, "1400"), "debit": Decimal(cost), "credit": 0},
                {"account": get_or_create_account(self.company, "1000"), "debit": 0, "credit": Decimal(cost)},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=code,
            name_ar=f"أصل {code}",
            acquisition_date=datetime.date(2026, 10, 1),
            depreciation_start_date=datetime.date(2026, 10, 1),
            original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            asset_account=get_account(self.company, "1400"),
            accumulated_depreciation_account=get_account(self.company, "1410"),
            depreciation_expense_account=get_account(self.company, "6400"),
            disposal_gain_account=get_account(self.company, "4210"),
            disposal_loss_account=get_account(self.company, "6401"),
        )
        asset.acquisition_journal = entry
        asset.acquisition_source = Asset.AcquisitionSource.CASH
        asset.save(update_fields=["acquisition_journal", "acquisition_source"])
        return asset

    def _payload(self):
        return period_depreciation(self.company, datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))

    def test_totals_equal_sum_of_rows_and_reconcile_to_the_ledger(self):
        payload = self._payload()

        for key in ("cost", "opening_accumulated", "period_charge", "closing_accumulated", "net_book_value"):
            rows_sum = sum((Decimal(row[key]) for row in payload["rows"]), Decimal("0"))
            self.assertEqual(rows_sum, Decimal(payload["totals"][key]), key)

        # قسط شهري واحد لكل أصل: 1200/12 = 100، والمجمع الختامي 200.
        self.assertEqual(Decimal(payload["totals"]["period_charge"]), Decimal("100.00"))
        self.assertEqual(Decimal(payload["totals"]["opening_accumulated"]), Decimal("100.00"))
        self.assertEqual(Decimal(payload["totals"]["closing_accumulated"]), Decimal("200.00"))

        for item in payload["reconciliation"]:
            self.assertEqual(Decimal(item["difference"]), Decimal("0"), item["account_code"])
            self.assertTrue(item["reconciled"])
        self.assertTrue(payload["reconciled"])

    def test_manual_entry_on_1410_shows_a_difference_and_does_not_write_it_off(self):
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 15),
            description="إهلاك إضافي بلا مستند",
            lines=[
                {"account": get_or_create_account(self.company, "6400"), "debit": Decimal("50"), "credit": 0},
                {"account": get_or_create_account(self.company, "1410"), "debit": 0, "credit": Decimal("50")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

        payload = self._payload()
        accum = next(item for item in payload["reconciliation"] if item["account_code"] == "1410")

        self.assertEqual(Decimal(accum["register_total"]), Decimal("200.00"))
        self.assertEqual(Decimal(accum["ledger_balance"]), Decimal("250.00"))
        self.assertEqual(Decimal(accum["difference"]), Decimal("50.00"))
        self.assertFalse(accum["reconciled"])
        # التقرير لم يكتب شيئًا: السجل كما هو.
        self.assertEqual(Decimal(payload["totals"]["closing_accumulated"]), Decimal("200.00"))

    def test_query_count_is_flat_with_more_assets(self):
        for index in range(2, 6):
            self._asset(f"A-{index}", "600")

        with CaptureQueriesContext(connection) as ctx:
            period_depreciation(self.company, datetime.date(2026, 10, 1), datetime.date(2026, 11, 30))

        self.assertLessEqual(len(ctx.captured_queries), 40, "سقف استعلامات إهلاك الفترة تجاوز الحد")
