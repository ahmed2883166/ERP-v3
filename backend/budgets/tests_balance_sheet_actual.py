"""فعلي حسابات الميزانية: الحركة معلنة، والحكم على الرصيد الختامي.

عيب ٢٠ ديسمبر ٢٠٢٦ (تقرير القوائم): سطر موازنة أصول ثابتة 50,000 وشراء
80,000 كان يعرض «فعلي 80,000» وانحرافًا +30,000 بلا إعلان أن 80,000
**حركة شراء** لا رصيد أصول — فيُقرأ كأن الأصول تجاوزت هدفها.

القرار: لحسابات الميزانية يُقاس الانحراف والتجاوز على **الرصيد الختامي**
مقابل المخطط (الموازنة عليها سقف رصيد مستهدف)، والحركة تبقى عمودًا مساعدًا
معلَنًا. لحسابات الإيراد/المصروف الحركة هي المقياس بطبيعتها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from core.services import create_fiscal_year
from retail.tests import make_company


class BalanceSheetActualTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # رصيد افتتاحي حقيقي: قيد افتتاحي في السنة السابقة، لا حركة في سنة
        # الموازنة. بهذا يختلف «الحركة» عن «الرصيد» ويظهر أثر الأساس.
        self.prior_fy = create_fiscal_year(self.company, 2025)
        self.fy = create_fiscal_year(self.company, 2026)
        ChartOfAccount.objects.get_or_create(
            company=self.company, code="1500", defaults={"name_ar": "أصول غير ملموسة", "kind": "asset"}
        )
        self.assets = get_account(self.company, "1500")
        self.cash = get_account(self.company, "1000")
        self.equity = get_account(self.company, "3100")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.assets,
            month=1,
            amount=Decimal("90000"),
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2025, 12, 31),
            description="افتتاحي",
            lines=[
                {"account": self.assets, "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": self.equity, "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            source_type="opening_entry",
            source_id="BS-OPEN",
        )
        day = datetime.date(self.fy.start_date.year, self.fy.start_date.month, 10)
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="شراء أصل",
            lines=[
                {"account": self.assets, "debit": Decimal("80000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("80000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # مصروف 500: يضمن وجود سطر أداء في التقرير ليُفحص أساسه.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="مصروف",
            lines=[
                {"account": get_account(self.company, "6000"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _row(self):
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        rows = {row["account_code"]: row for row in report["rows"]}
        return report, rows["1500"]

    def test_actual_is_the_period_movement_and_the_balance_is_shown(self):
        """الحركة 80,000 (بلا الافتتاحي)، والرصيد الختامي 100,000."""
        report, row = self._row()
        self.assertEqual(Decimal(row["actual"]), Decimal("80000.00"))
        self.assertEqual(row["basis_ar"], "حركة الفترة (بلا الافتتاحي)")
        self.assertEqual(Decimal(row["closing_balance"]), Decimal("100000.00"))
        self.assertEqual(row["variance_basis_ar"], "الرصيد الختامي")
        self.assertIn("حركة الفترة", report["balance_sheet_actual_note_ar"])

    def test_overrun_is_measured_on_the_closing_balance(self):
        """رصيد 100,000 مقابل هدف 90,000 ⇒ تجاوز +10,000 بمعنى الرصيد.

        الحركة 80,000 وحدها كانت تعطي «لا تجاوز» — وهو العيب الأصلي.
        """
        _report, row = self._row()
        self.assertEqual(Decimal(row["variance"]), Decimal("10000.00"))
        self.assertTrue(row["overrun"])
        self.assertEqual(Decimal(row["actual"]), Decimal("80000.00"))

    def test_no_overrun_when_the_balance_is_below_the_target(self):
        """رصيد 100,000 مقابل مخطط 120,000 ⇒ لا تجاوز، والحركة معلنة."""
        BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy, account=self.assets, month=1).update(
            amount=Decimal("120000")
        )
        _report, row = self._row()
        self.assertEqual(Decimal(row["closing_balance"]), Decimal("100000.00"))
        self.assertEqual(Decimal(row["actual"]), Decimal("80000.00"))
        self.assertEqual(Decimal(row["variance"]), Decimal("-20000.00"))
        self.assertFalse(row["overrun"])

    def test_zero_closing_balance_is_a_zero_not_a_missing_balance(self):
        """رصيد صفري (شراء كامل ثم استبعاد كامل): لا تجاوز وهميًا على صفر.

        `trial_balance` لا يُرجع سطرًا لحساب صافي حركته صفر، فغياب الرصيد
        يعني صفرًا لا «بلا رصيد» — وإلا رجع الأساس للحركة (−20,000) وظهر
        انحراف مضلل بدل مقارنة الرصيد الصفري بالمخطط.
        """
        day = datetime.date(self.fy.start_date.year, self.fy.start_date.month, 20)
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="استبعاد كامل",
            lines=[
                {"account": self.cash, "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": self.assets, "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        _report, row = self._row()
        self.assertEqual(Decimal(row["closing_balance"]), Decimal("0.00"))
        # الحركة معلنة: 80,000 شراء − 100,000 استبعاد = −20,000.
        self.assertEqual(Decimal(row["actual"]), Decimal("-20000.00"))
        self.assertEqual(Decimal(row["variance"]), Decimal("-90000.00"))
        self.assertFalse(row["overrun"])

    def test_profit_and_loss_rows_are_marked_as_flows(self):
        """حساب الإيراد/المصروف حركة بطبيعته — الأساس معلن كذلك."""
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        flows = [row for row in report["rows"] if row["kind"] in ("revenue", "expense")]
        self.assertTrue(flows, "لا يوجد سطر أداء في التقرير")
        for row in flows:
            self.assertEqual(row["basis_ar"], "حركة الفترة (إيراد/مصروف)")
            self.assertEqual(row["variance_basis_ar"], "حركة الفترة")
            self.assertIsNone(row["closing_balance"])
