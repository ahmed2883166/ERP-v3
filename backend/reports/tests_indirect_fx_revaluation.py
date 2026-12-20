"""إعادة تقييم العملة في التدفقات غير المباشرة: تُحسب مرة واحدة.

عيب ٢٠ ديسمبر ٢٠٢٦ (تقرير القوائم):
- ربح تقييم ذمم داخل صافي الربح **وداخل** تغير العملاء في رأس المال العامل
  ⇒ يُحسب مرتين، والتسوية صفر بعد الإقفال فلا يلغيه شيء.
- ربح تقييم بنك: المباشرة تعزله في `fx_effect`، وغير المباشرة لم تكن تُظهر
  سطرًا له فيقع الفرق في «غير مصنف».
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from reports.services import cash_flow, cash_flow_indirect
from retail.tests import make_company


class IndirectFxRevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2025)  # لتاريخ القيد الافتتاحي
        self.fy = create_fiscal_year(self.company, 2026)
        self.receivable = get_account(self.company, "1100")
        self.cash = get_account(self.company, "1000")
        self.equity = get_account(self.company, "3100")
        ChartOfAccount.objects.get_or_create(
            company=self.company, code="4710", defaults={"name_ar": "فروق عملة — ربح", "kind": "revenue"}
        )
        self.fx_gain = get_account(self.company, "4710")
        # رصيد افتتاحي: ذمة 10,000 قبل السنة.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2025, 12, 31),
            description="افتتاحي",
            lines=[
                {"account": self.receivable, "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": self.equity, "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            source_type="opening_entry",
            source_id="FX-OPEN",
        )
        # إعادة تقييم الذمة: ربح 2,000 بلا تدفق.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 10),
            description="تقييم ذمم",
            lines=[
                {"account": self.receivable, "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": self.fx_gain, "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            source_type="fx_revaluation",
            source_id="FX-AR",
        )
        # إعادة تقييم بنك: ربح 3,000 على حساب نقدي.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 20),
            description="تقييم بنك",
            lines=[
                {"account": self.cash, "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": self.fx_gain, "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            source_type="fx_revaluation",
            source_id="FX-BANK",
        )

    def _indirect(self):
        return cash_flow_indirect(self.company, self.fy.start_date, self.fy.end_date)

    def test_receivable_revaluation_is_not_counted_twice(self):
        """ربح تقييم الذمة 2,000 في الربح فقط، وتغير العملاء لا يشمله."""
        report = self._indirect()
        receivables = next(row for row in report["working_capital"] if row["key"] == "receivables")
        self.assertEqual(Decimal(receivables["change"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["net_income"]), Decimal("5000.00"))

    def test_fx_effect_is_a_line_and_totals_match_the_direct_method(self):
        """ربح تقييم البنك 3,000 سطر أثر عملة، والإجماليان يتساويان."""
        report = self._indirect()
        direct = cash_flow(self.company, self.fy.start_date, self.fy.end_date)
        self.assertEqual(Decimal(report["fx_effect"]), Decimal("3000.00"))
        self.assertEqual(Decimal(report["operating"]["net"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["net_cash_flow"]), Decimal(direct["net_cash_flow"]))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))


class IndirectFxLiabilityTests(TestCase):
    """الطرف الآخر: إعادة تقييم **التزام** (مورد) — انعكاس الإشارة للخصوم."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2025)
        self.fy = create_fiscal_year(self.company, 2026)
        self.payable = get_account(self.company, "2000")
        self.inventory = get_account(self.company, "1200")
        self.cash = get_account(self.company, "1000")
        for code, name, kind in (
            ("4710", "فروق عملة — ربح", "revenue"),
            ("5720", "فروق عملة — خسارة", "expense"),
        ):
            ChartOfAccount.objects.get_or_create(
                company=self.company, code=code, defaults={"name_ar": name, "kind": kind}
            )
        self.fx_gain = get_account(self.company, "4710")
        self.fx_loss = get_account(self.company, "5720")
        # افتتاحي: مخزون 5,000 مقابل مورد 5,000.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2025, 12, 31),
            description="افتتاحي",
            lines=[
                {"account": self.inventory, "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": self.payable, "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            source_type="opening_entry",
            source_id="FXL-OPEN",
        )
        # تقييم المورد: خسارة 500 تزيد الالتزام بلا تدفق.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 10),
            description="تقييم مورد",
            lines=[
                {"account": self.fx_loss, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.payable, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            source_type="fx_revaluation",
            source_id="FX-AP",
        )
        # تقييم بنك: ربح 300 على النقدية.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 20),
            description="تقييم بنك",
            lines=[
                {"account": self.cash, "debit": Decimal("300"), "credit": Decimal("0")},
                {"account": self.fx_gain, "debit": Decimal("0"), "credit": Decimal("300")},
            ],
            source_type="fx_revaluation",
            source_id="FX-BANK2",
        )

    def _report(self):
        return cash_flow_indirect(self.company, self.fy.start_date, self.fy.end_date)

    def test_payable_revaluation_is_not_counted_twice(self):
        """تغير الموردين 0.00: خسارة التقييم في الربح فقط لا في رأس المال العامل."""
        report = self._report()
        payables = next(row for row in report["working_capital"] if row["key"] == "payables")
        self.assertEqual(Decimal(payables["change"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["net_income"]), Decimal("-200.00"))

    def test_liability_side_totals_match_the_direct_method(self):
        """التشغيلي 0.00 · fx_effect 300 · غير مصنف 0.00 · غير المباشرة = المباشرة."""
        report = self._report()
        direct = cash_flow(self.company, self.fy.start_date, self.fy.end_date)
        fx_adjustment = next(row for row in report["adjustments"] if row["key"] == "fx_differences")
        self.assertEqual(Decimal(fx_adjustment["amount"]), Decimal("200.00"))
        self.assertEqual(Decimal(report["operating"]["net"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["fx_effect"]), Decimal("300.00"))
        self.assertEqual(Decimal(report["net_cash_flow"]), Decimal("300.00"))
        self.assertEqual(Decimal(report["net_cash_flow"]), Decimal(direct["net_cash_flow"]))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))
