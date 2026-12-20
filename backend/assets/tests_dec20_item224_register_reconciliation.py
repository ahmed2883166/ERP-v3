"""مطابقة سجل الأصول بأرصدة حسابات الفئات في الأستاذ (بند ٢٢٤).

تقرير السجل كان يعطي تكلفة ومجمعًا وقيمة دفترية من مستندات الأصول وحدها،
بلا أي ربط بأرصدة حسابات الفئات في الأستاذ. فرق بين الاثنين (قيد ناقص،
أصل بلا ترحيل، فئة مربوطة بحساب آخر) لا يظهر في أي مخرج — فيُقفل العميل
على سجل يخالف ميزانه بلا إنذار.

المطابقة قراءة فقط: تعرض لكل فئة تكلفة السجل ومجمعه مقابل رصيد حساب
الفئة وحساب مجمعها، والفرق، ونطاق الفرع، والفئات غير المربوطة بحساب.
"""

from decimal import Decimal

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal

from .models import AssetCategory
from .tests import ACQUISITION_DATE, AssetsTestBase


class RegisterReconciliationTests(AssetsTestBase):
    def _reconcile(self, **params):
        query = f"?company={self.company.id}"
        for key, value in params.items():
            query += f"&{key}={value}"
        resp = self.client.get(f"/api/assets/reports/register/reconciliation/{query}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def _acquired(self, cost="120000", life=12):
        """أصل مقتنى نقدًا — التمويل أولًا وإلا رفض حارس الرصيد السالب."""
        self._fund(self.cash)
        asset = self._create_asset(cost=cost, life=life)
        self._acquire_cash(asset["id"])
        return asset

    def _row(self, payload):
        """صف المطابقة لحساب الأصول 1400 — التجميع بالحساب لا بالفئة."""
        return next(row for row in payload["rows"] if row["asset_account"] == "1400")

    def test_register_matches_the_ledger_after_acquisition(self):
        self._acquired()

        payload = self._reconcile()
        row = self._row(payload)
        self.assertEqual(row["register_cost"], "120000.00")
        self.assertEqual(row["ledger_cost"], "120000.00")
        self.assertEqual(row["cost_difference"], "0.00")
        self.assertEqual(row["accumulated_difference"], "0.00")
        self.assertTrue(row["matches"])
        self.assertTrue(payload["matches"])

    def test_unposted_ledger_entry_shows_as_a_difference(self):
        """قيد ناقص في الأستاذ = فرق ظاهر، لا سكوت."""
        self._acquired()
        # قيد يدوي يزيد حساب الأصل بلا مستند أصل مقابل.
        asset_account = get_account(self.company, "1400")
        post_journal(
            company=self.company,
            entry_date=ACQUISITION_DATE,
            description="تكلفة أصل بلا مستند",
            lines=[
                {"account": asset_account, "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            branch=self.branch,
        )

        payload = self._reconcile()
        row = self._row(payload)
        self.assertEqual(row["ledger_cost"], "125000.00")
        self.assertEqual(row["cost_difference"], "-5000.00")
        self.assertFalse(row["matches"])
        self.assertFalse(payload["matches"])

    def test_accumulated_depreciation_is_compared_on_its_credit_side(self):
        self._acquired()
        self._run()

        payload = self._reconcile()
        row = self._row(payload)
        self.assertEqual(Decimal(row["register_accumulated"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["ledger_accumulated"]), Decimal("10000.00"))
        self.assertEqual(row["accumulated_difference"], "0.00")

    def test_branch_scope_limits_both_sides(self):
        self._acquired()
        payload = self._reconcile(branch=self.branch.pk)
        row = self._row(payload)
        self.assertEqual(row["register_cost"], "120000.00")
        self.assertEqual(row["cost_difference"], "0.00")
        self.assertEqual(payload["branch"], self.branch.pk)

    def test_category_without_its_own_account_falls_back_to_the_system_account(self):
        """الفئة غير المربوطة تُقارن على 1400/1410 — وهو ما تُرحَّل عليه فعلًا."""
        self._acquired()
        category = self._category()
        category.asset_account = None
        category.accumulated_depreciation_account = None
        category.save(update_fields=["asset_account", "accumulated_depreciation_account"])

        payload = self._reconcile()
        row = self._row(payload)
        self.assertEqual(row["cost_difference"], "0.00")
        self.assertEqual(payload["unmapped"], [])
        self.assertTrue(payload["matches"])

    def test_same_arabic_name_on_different_accounts_stays_apart(self):
        """الانتماء بالمعرّف لا بالاسم: `name_ar` مش فريد.

        فئتان بنفس الاسم العربي على حسابين مختلفين كانتا بتتنسبا لنفس زوج
        الحسابات، فأصول فئة تتحسب على حساب فئة تانية — فرق وهمي يخفي فرقًا
        حقيقيًا، وهو عكس غرض التقرير.
        """
        equipment = self._category()
        second_asset_account = ChartOfAccount.objects.create(
            company=self.company, code="1402", name_ar="أصول معدات بديلة", kind=ChartOfAccount.Kind.ASSET
        )
        AssetCategory.objects.create(
            company=self.company,
            code="equip2",
            name_ar=equipment.name_ar,
            asset_account=second_asset_account,
            accumulated_depreciation_account=equipment.accumulated_depreciation_account,
            depreciation_expense_account=equipment.depreciation_expense_account,
            disposal_gain_account=equipment.disposal_gain_account,
            disposal_loss_account=equipment.disposal_loss_account,
        )
        self._fund(self.cash)
        first = self._create_asset(cost="120000")
        self._acquire_cash(first["id"])
        second = self._create_asset(cost="50000", category="equip2")
        self._acquire_cash(second["id"])

        payload = self._reconcile()
        by_account = {row["asset_account"]: row for row in payload["rows"]}
        self.assertEqual(by_account["1400"]["register_cost"], "120000.00")
        self.assertEqual(by_account["1400"]["ledger_cost"], "120000.00")
        self.assertEqual(by_account["1400"]["assets"], 1)
        self.assertEqual(by_account["1402"]["register_cost"], "50000.00")
        self.assertEqual(by_account["1402"]["ledger_cost"], "50000.00")
        self.assertEqual(by_account["1402"]["assets"], 1)
        self.assertEqual(by_account["1400"]["cost_difference"], "0.00")
        self.assertEqual(by_account["1402"]["cost_difference"], "0.00")
        self.assertTrue(payload["matches"])
