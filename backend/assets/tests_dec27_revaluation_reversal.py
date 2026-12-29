"""ب٢٢ (تقرير المراجعة العميقة ٢٦ ديسمبر): عكس إعادة تقييم بعد سنة إهلاك.

قبل الإصلاح: عكس التقييم كان يُبقي أقساط الفترة بين التعديل والعكس محسوبة
على الأساس الملغى، فيبقى المجمع أعلى من المسار الأصلي ويتغيّر القسط اللاحق
(71,199.96 بدل 64,800 والقسط 1,533.34 بدل 1,800).

بعد الإصلاح: التعديل المعكوس لا وجود له في محرك الإهلاك — لا في الأحداث ولا
في القيمة التاريخية — وإعادة الحساب تبدأ من تاريخ التعديل، فتُصحَّح أقساط
الفترة الوسطى أيضًا ويعود الأساس الأصلي كاملًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalLine
from assets.services import _effective_depreciations, record_revaluation, reverse_asset_adjustment
from assets.tests import AssetsTestBase
from core.models import Period
from core.services import create_fiscal_year
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class RevaluationReversalAfterDepreciationTests(AssetsTestBase):
    def _depreciate(self, start_year, start_month, months):
        year, month = start_year, start_month
        for _ in range(months):
            self._run(year, month)
            month += 1
            if month > 12:
                month = 1
                year += 1

    def _accumulated(self):
        return sum(
            (row.amount for row in _effective_depreciations().filter(asset=self.asset)),
            Decimal("0"),
        )

    def test_reversal_after_a_year_of_depreciation_restores_the_original_charge(self):
        for year in (2023, 2024, 2025, 2026, 2027):
            create_fiscal_year(self.company, year)
        # أصل 120,000 · تخريدية 12,000 · 60 شهرًا → قسط 1,800.
        data = self._create_asset(cost="120000", life=60, salvage="12000", acquisition_date="2024-01-01")
        self.asset = self._asset(data["id"])
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2023, 12, 1),
            description="تمويل",
            created_by=self.user,
        )
        self._acquire_cash(data["id"])
        self._depreciate(2024, 1, 24)
        self.assertEqual(self._accumulated(), Decimal("43200.00"))
        self.assertEqual(self.asset.original_cost - self._accumulated(), Decimal("76800.00"))

        # إعادة تقييم 2026-01-01 من 76,800 إلى 96,000 → احتياطي 19,200 وقسط 2,333.33.
        adjustment = record_revaluation(self.asset, Decimal("96000"), datetime.date(2026, 1, 1), user=self.user)
        self._depreciate(2026, 1, 12)
        self.assertEqual(self._accumulated(), Decimal("71199.96"))

        # عكس التقييم في 2027-01-01: الأساس الأصلي كاملًا، لا 6,400 زائدة.
        reverse_asset_adjustment(
            adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=datetime.date(2027, 1, 1)
        )
        self.assertEqual(self._accumulated(), Decimal("64800.00"))

        # والقسط التالي (يناير 2027) يعود 1,800 لا 1,533.34.
        self._run(2027, 1)
        january = self.asset.depreciations.filter(period_date=datetime.date(2027, 1, 31)).first()
        self.assertIsNotNone(january)
        self.assertEqual(january.amount, Decimal("1800.00"))
        self.assertEqual(self._accumulated(), Decimal("66600.00"))

    def test_undoing_the_reversal_brings_the_revaluation_depreciation_back(self):
        for year in (2023, 2024, 2025, 2026, 2027):
            create_fiscal_year(self.company, year)
        data = self._create_asset(cost="120000", life=60, salvage="12000", acquisition_date="2024-01-01")
        self.asset = self._asset(data["id"])
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2023, 12, 1),
            description="تمويل",
            created_by=self.user,
        )
        self._acquire_cash(data["id"])
        self._depreciate(2024, 1, 24)
        adjustment = record_revaluation(self.asset, Decimal("96000"), datetime.date(2026, 1, 1), user=self.user)
        self._depreciate(2026, 1, 12)
        reversal = reverse_asset_adjustment(
            adjustment, user=self.user, reason="خطأ", event_date=datetime.date(2027, 1, 1)
        )
        self.assertEqual(self._accumulated(), Decimal("64800.00"))

        # إلغاء العكس يعيد أثر التقييم كاملًا: 43,200 + 12 × 2,333.33.
        from assets.services import reverse_adjustment_reversal

        reverse_adjustment_reversal(
            reversal, user=self.user, reason="العكس نفسه خطأ", event_date=datetime.date(2027, 2, 1)
        )
        self.assertEqual(self._accumulated(), Decimal("71199.96"))

    def _schedule_total(self, cutoff):
        return sum(
            (row.amount for row in _effective_depreciations().filter(asset=self.asset, period_date__lte=cutoff)),
            Decimal("0"),
        )

    def _gl_accumulated(self, cutoff):
        totals = JournalLine.objects.filter(
            account=self.asset.accumulated_depreciation_account,
            entry__company=self.company,
            entry__entry_date__lte=cutoff,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))

    def test_reversal_in_a_closed_period_never_touches_the_closed_year(self):
        """عكس تعديل قيمة بعد إقفال سنته: الماضي كما رُحّل، والفرق يتحمّله المستقبل.

        السنة المقفلة لا تُمس — لا في الأستاذ ولا في جدولها — وفرق التصحيح
        (−6,399.96) لا يُرحَّل قيدًا رجعيًا ولا كسطر سالب: يُحمَّل على الأقساط
        اللاحقة بإعادة حساب مستقبلية، فينتهي العمر على التخريدية بالضبط
        (108,000 = التكلفة − التخريدية) ويظل مجموع الجدول = رصيد الأستاذ في
        أي تاريخ.
        """
        for year in (2021, 2022, 2023, 2024, 2025, 2026):
            create_fiscal_year(self.company, year)
        # أصل 120,000 · تخريدية 12,000 · 60 شهرًا من 2022-01-01 → قسط 1,800.
        data = self._create_asset(cost="120000", life=60, salvage="12000", acquisition_date="2022-01-01")
        self.asset = self._asset(data["id"])
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2021, 12, 1),
            description="تمويل",
            created_by=self.user,
        )
        self._acquire_cash(data["id"])
        self._depreciate(2022, 1, 24)
        self.assertEqual(self._accumulated(), Decimal("43200.00"))

        # إعادة تقييم 2024-01-01: 76,800 → 96,000، والقسط 2,333.33.
        adjustment = record_revaluation(self.asset, Decimal("96000"), datetime.date(2024, 1, 1), user=self.user)
        self._depreciate(2024, 1, 12)
        self.assertEqual(self._accumulated(), Decimal("71199.96"))

        # إقفال 2024 قبل العكس.
        Period.objects.filter(fiscal_year__company=self.company, start_date__year=2024).update(is_closed=True)
        closed_rows = {row.period_date: row.amount for row in self.asset.depreciations.filter(period_date__year=2024)}
        self.assertEqual(len(closed_rows), 12)
        self.assertEqual(sum(closed_rows.values(), Decimal("0")), Decimal("27999.96"))

        reverse_asset_adjustment(
            adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=datetime.date(2025, 1, 1)
        )

        # (ب) سطور السنة المقفلة كما هي حرفيًا — لا تعديل ولا سطر جديد ولا قيد رجعي.
        after = {row.period_date: row.amount for row in self.asset.depreciations.filter(period_date__year=2024)}
        self.assertEqual(after, closed_rows)
        self.assertEqual(self._gl_accumulated(datetime.date(2024, 12, 31)), Decimal("71199.96"))

        # (ج) مجموع الجدول = رصيد الأستاذ في كل تاريخ، والمقفلة منها بالذات.
        for cutoff in (
            datetime.date(2022, 12, 31),
            datetime.date(2023, 12, 31),
            datetime.date(2024, 12, 31),
            datetime.date(2025, 6, 30),
        ):
            self.assertEqual(self._schedule_total(cutoff), self._gl_accumulated(cutoff), cutoff)

        # القسط من أول فترة مفتوحة: القيمة الدفترية الفعلية 48,800.04 على
        # المتبقي 24 شهرًا = 1,533.34 — لا 1,800 (المسار المصحح وحده) ولا
        # 6,399.96 تُطرح من سطر سنة مقفلة.
        self._depreciate(2025, 1, 1)
        january = self.asset.depreciations.get(period_date=datetime.date(2025, 1, 31))
        self.assertEqual(january.amount, Decimal("1533.34"))

        # (أ) مجموع العمر كله = التكلفة − التخريدية، والجدول = الأستاذ للنهاية.
        self._depreciate(2025, 2, 23)
        self.assertEqual(self._schedule_total(datetime.date(2026, 12, 31)), Decimal("108000.00"))
        self.assertEqual(self._gl_accumulated(datetime.date(2026, 12, 31)), Decimal("108000.00"))
