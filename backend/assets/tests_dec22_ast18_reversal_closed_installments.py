"""عكس إعادة تقييم أصل أقساطه اللاحقة في فترة مقفلة.

عكس إعادة التقييم يردّ تكلفة السجل ثم يعيد حساب الأقساط اللاحقة (كل قسط
بعد تاريخ العكس) بقيود تصحيح مؤرخة بتاريخ كل قسط
(``_recalculate_later_depreciation``). تاريخ قسط داخل فترة مقفلة كان
يرفضه ``post_journal`` فيفشل العكس كله (``transaction.atomic``): مستند
إعادة تقييم خاطئ يبقى بلا أي مسار تصحيح بمجرد إقفال شهر واحد من أشهره
اللاحقة — ولا مخرج إلا فتح الفترة المقفلة، أي نقض الإقفال.

الإصلاح: قيد التصحيح يُرحَّل في أول يوم مفتوح من تاريخ القسط
(``first_open_entry_date``) — القاعدة نفسها المستخدمة في عكس الفاتورة
المجمعة وعكس الاستحقاقات. القسط يبقى بسطره وتاريخه، والفرق يظهر بقيد
تصحيح في الفترة المفتوحة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_revaluation,
    resolve_asset_accounts,
    reverse_asset_adjustment,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.models import Period
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

REVERSAL_DATE = datetime.date(2026, 3, 1)


class ReversalWithClosedLaterInstallmentsTests(TestCase):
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
        accounts = resolve_asset_accounts(self.company, category=self.category)
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة عكس تقييم بعد الإقفال",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(self.asset, self.cash.pk, user=self.user)
        self.asset = Asset.objects.get(pk=self.asset.pk)
        for month in (1, 2):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        # إعادة تقييم في أول مارس، ثم أقساط مارس..أغسطس على الأساس الجديد.
        self.adjustment = record_revaluation(self.asset, Decimal("150000"), REVERSAL_DATE, user=self.user)
        for month in (3, 4, 5, 6, 7, 8):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)

    def _corrections(self):
        return JournalEntry.objects.filter(
            company=self.company, source_type="asset_depreciation_correction", source_id=str(self.asset.pk)
        )

    def _close(self, month):
        period = Period.objects.get(fiscal_year__company=self.company, start_date=datetime.date(2026, month, 1))
        period.is_closed = True
        period.save(update_fields=["is_closed"])

    def test_reversal_succeeds_when_a_later_installment_month_is_closed(self):
        self._close(4)
        reversal = reverse_asset_adjustment(
            self.adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=REVERSAL_DATE
        )
        self.assertEqual(reversal.status, "POSTED")
        asset = Asset.objects.get(pk=self.asset.pk)
        self.assertEqual(asset.base_cost, Decimal("120000.00"))
        self.assertEqual(gl_balance(self.company, asset.asset_account.code), Decimal("120000.00"))

    def _gl_accumulated(self, cutoff):
        totals = JournalLine.objects.filter(
            account=self.asset.accumulated_depreciation_account,
            entry__company=self.company,
            entry__entry_date__lte=cutoff,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))

    def _schedule_total(self, cutoff):
        return AssetDepreciation.objects.filter(asset=self.asset, period_date__lte=cutoff).aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0")

    def test_a_closed_installment_is_never_touched_and_the_difference_moves_forward(self):
        """الفترة المقفلة ما تتلمسش، وفرق التصحيح يتحمّله المستقبل.

        السياسة: قسط الشهر المقفول يبقى بتاريخه ومبلغه كما رُحّل — لا يُعاد
        كتابته ولا يُرحَّل له قيد تصحيح في أول يوم مفتوح. الفرق يُحمَّل على
        الأقساط المفتوحة اللاحقة بإعادة تسعيرها من القيمة الدفترية الفعلية
        المُرحّلة (تعديل تقدير مستقبلي)، لا بقيد تصحيح رجعي.

        كان قبل الإصلاح: صف أبريل يُعاد كتابته (2,586.21 ← 2,000.00) ويُرحَّل
        قيد تصحيح في 2026-05-01 لترقيع الفرق، فيبقى مجموع الجدول 8,000 مقابل
        رصيد الأستاذ 8,586.21 في 2026-04-30 — جدول إهلاك لا يطابق الأستاذ في
        نهاية شهر مقفول، والفرق يُطارد الأستاذ إلى الأبد.
        """
        self._close(4)
        entries_before = set(JournalEntry.objects.filter(company=self.company).values_list("pk", flat=True))
        reverse_asset_adjustment(self.adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=REVERSAL_DATE)

        # (١) قسط الشهر المقفول: نفس التاريخ ونفس المبلغ، لا يُعاد كتابته.
        april = AssetDepreciation.objects.filter(asset=self.asset, period_date=datetime.date(2026, 4, 30)).first()
        self.assertIsNotNone(april)
        self.assertEqual(april.amount, Decimal("2586.21"))

        # (٢) لا قيد تصحيح في أول يوم مفتوح — ولا أي قيد لقسط مقفول.
        dates = sorted(entry.entry_date for entry in self._corrections())
        self.assertNotIn(datetime.date(2026, 5, 1), dates)
        self.assertFalse(self._corrections().filter(entry_date=datetime.date(2026, 5, 1)).exists())

        # (٤) ولا قيد جديد بتاريخ داخل الفترة المقفلة نفسها بسبب العكس.
        new_entries = JournalEntry.objects.filter(company=self.company).exclude(pk__in=entries_before)
        self.assertFalse(
            new_entries.filter(
                entry_date__gte=datetime.date(2026, 4, 1), entry_date__lte=datetime.date(2026, 4, 30)
            ).exists()
        )

        # (٥) الفرق اتحمّل على الأقساط المفتوحة اللاحقة: 2,000 − 10.47.
        may = AssetDepreciation.objects.get(asset=self.asset, period_date=datetime.date(2026, 5, 31))
        self.assertEqual(may.amount, Decimal("1989.53"))

        # (٣) الثابت: مجموع الجدول = رصيد الأستاذ في كل تاريخ، والمقفول منها بالذات.
        for cutoff in (datetime.date(2026, 4, 30), datetime.date(2026, 5, 31)):
            self.assertEqual(self._schedule_total(cutoff), self._gl_accumulated(cutoff), cutoff)

    def test_corrections_keep_their_installment_date_when_the_month_is_open(self):
        reverse_asset_adjustment(self.adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=REVERSAL_DATE)
        dates = sorted(entry.entry_date for entry in self._corrections())
        self.assertEqual(
            dates,
            [
                datetime.date(2026, 3, 31),
                datetime.date(2026, 4, 30),
                datetime.date(2026, 5, 31),
                datetime.date(2026, 6, 30),
                datetime.date(2026, 7, 31),
                datetime.date(2026, 8, 31),
            ],
        )
