"""اختبارات fixes10 بنود 4-6 — الأصول الثابتة.

4. تكلفة السجل مقابل فواتير الاقتناء: فاتورتان مجموعهما يختلف عن
   تكلفة السجل تُزامنان السجل على مجموعهما بالعملة الأساسية، فلا
   ينفصل دفتر الأستاذ 1400 عن أساس الإهلاك.
5. اضمحلال/إعادة تقييم بتاريخ رجعي: أقساط الإهلاك المرحّلة بعد
   تاريخ الحدث تُعاد حسابها على الأساس الجديد بقيود تصحيح.
6. الأصل المستبعد خارج إجماليات تقرير السجل القائمة، ويبقى في
   الصفوف بحالته، فتطابق الإجماليات دفتر الأستاذ 1400/1410.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    acquire_asset_via_invoice,
    dispose_asset,
    next_asset_code,
    record_impairment,
    record_revaluation,
    register_report,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from partners.models import Supplier
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class Fixes10AssetsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")

    def _asset(self, cost="120000", life=60):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        return Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal("0"),
            useful_life_months=life,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )

    def _cash_asset(self, cost="120000", life=60):
        asset = self._asset(cost=cost, life=life)
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    # ---------------------------------------------------------- بند 4
    def test_two_invoices_sum_differing_from_register_syncs_cost(self):
        # سجل 100000، فاتورتا اقتناء 70000 + 50000 = 120000:
        # السجل يصبح 120000 فيطابق 1400، والإهلاك على أساس الفواتير لا 100000.
        asset = self._asset(cost="100000")
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("70000"),
            invoice_date=datetime.date(2026, 1, 1),
            user=self.user,
        )
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("70000"))
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("50000"),
            invoice_date=datetime.date(2026, 1, 2),
            user=self.user,
        )
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("120000"))
        asset.check_cost_consistent()
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-120000"))
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        # سياسة fixes14: الفاتورة الثانية (2 يناير) رسملة لاحقة
        # لبداية الإهلاك، فلا تدخل في فترة قبل تاريخها: يناير
        # مقسوم عند 2 يناير بين أساس 70000 وأساس 120000 على
        # العمر المتبقي، لا قسط 120000/60 = 2000 كاملًا
        # (انظر tests_capitalization_event لفاتورة 15 يناير).
        # العمر المتبقي شهور صحيحة (قرار 2026-12-20): 1946.24 لا
        # 1948.25 التي كانت تحسب على عمر كسري (59.0323 شهرًا).
        self.assertEqual(asset.accumulated_depreciation, Decimal("1946.24"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-1946.24"))

    # ---------------------------------------------------------- بند 5
    def test_backdated_impairment_recalculates_later_installments(self):
        # أصل 120000/60 شهرًا: إهلاك يناير-مايو 2000×5 مرحّل، ثم
        # اضمحلال 54000 مؤرخ 31 مارس. القيمة قبل الاضمحلال 114000،
        # بعده 60000 على عمر متبقٍّ 57 شهرًا: قسط أبريل/مايو الصحيح
        # 60000/57 = 1052.63 لا 2000، فيُصحَّح كلٌّ منهما بـ −947.37.
        asset = self._cash_asset()
        for month in (1, 2, 3, 4, 5):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        record_impairment(asset, amount=Decimal("54000"), event_date=datetime.date(2026, 3, 31), user=self.user)
        rows = {
            row.period_date.month: row.amount
            for row in AssetDepreciation.objects.filter(asset=asset).order_by("period_date")
        }
        self.assertEqual(
            rows,
            {
                1: Decimal("2000"),
                2: Decimal("2000"),
                3: Decimal("2000"),
                4: Decimal("1052.63"),
                5: Decimal("1052.63"),
            },
        )
        asset.refresh_from_db()
        # المجمع: إهلاك 8105.26 + اضمحلال 54000 = 62105.26،
        # والقيمة الدفترية 60000 − قسطا أبريل/مايو = 57894.74.
        self.assertEqual(asset.accumulated_depreciation, Decimal("62105.26"))
        self.assertEqual(asset.net_book_value, Decimal("57894.74"))
        # دفتر الأستاذ يطابق السجل: المجمع والمصروف (إهلاك + اضمحلال).
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-62105.26"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("62105.26"))
        # قسط يونيو التالي على الأساس الجديد أيضًا لا القديم.
        run_monthly_depreciation(self.company, 2026, 6, user=self.user)
        june = AssetDepreciation.objects.get(asset=asset, period_date=datetime.date(2026, 6, 30))
        self.assertEqual(june.amount, Decimal("1052.63"))

    def test_backdated_revaluation_recalculates_later_installments(self):
        # إعادة تقييم مؤرخة 31 مارس إلى 130000 (قيمة مارس 114000،
        # فرق 16000، التكلفة 136000): قسط أبريل/مايو الصحيح
        # 130000/57 = 2280.70 لا 2000، فيُصحَّح كلٌّ منهما بـ +280.70.
        asset = self._cash_asset()
        for month in (1, 2, 3, 4, 5):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        record_revaluation(
            asset,
            new_book_value=Decimal("130000"),
            event_date=datetime.date(2026, 3, 31),
            user=self.user,
        )
        rows = {
            row.period_date.month: row.amount
            for row in AssetDepreciation.objects.filter(asset=asset).order_by("period_date")
        }
        self.assertEqual(rows[4], Decimal("2280.70"))
        self.assertEqual(rows[5], Decimal("2280.70"))
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("136000"))
        # المجمع 6000 + 4561.40 = 10561.40؛ القيمة 125438.60.
        self.assertEqual(asset.accumulated_depreciation, Decimal("10561.40"))
        self.assertEqual(asset.net_book_value, Decimal("125438.60"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("136000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-10561.40"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("10561.40"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-16000"))

    # ---------------------------------------------------------- بند 6
    def test_disposed_asset_excluded_from_register_totals_but_listed(self):
        asset = self._cash_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        dispose_asset(
            asset,
            disposal_date=datetime.date(2026, 1, 31),
            proceeds=Decimal("0"),
            user=self.user,
        )
        report = register_report(self.company)
        # الأصل يبقى في الصفوف بحالته وتاريخه...
        self.assertEqual(len(report["rows"]), 1)
        row = report["rows"][0]
        self.assertEqual(row["code"], asset.code)
        self.assertEqual(row["status"], Asset.Status.DISPOSED)
        self.assertEqual(Decimal(row["original_cost"]), Decimal("120000"))
        # ...وخارج الإجماليات القائمة، فتطابق دفتر الأستاذ المقفل.
        self.assertEqual(Decimal(report["totals"]["cost"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["accumulated"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["net_book_value"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))
