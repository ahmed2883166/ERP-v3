"""١٥٦ — مجمل الربح في قائمة الدخل: إيراد − تكلفة مبيعات بلا تكرار.

البند المطلوب التأكد منه: هل بناء مجمل الربح من كل حسابات الإيراد (ما عدا
زيادة المخزون) ثم خصم تكلفة المبيعات يضاعف الإيراد أو يحسب زيادة المخزون
مرتين. التست يثبت بالأرقام أن الإيراد يظهر مرة واحدة، ومجمل الربح =
إيراد − تكلفة مبيعات، وأن مجموع سطور كل بند يساوي إجماليه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import income_statement

D = Decimal


class GrossProfitNoDoubleCountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        # إيراد 100,000 · تكلفة مبيعات 60,000 · مصروف تشغيلي 10,000.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 10),
            description="دورة شهر",
            lines=[
                {"account": "1100", "debit": D("100000"), "credit": D("0")},
                {"account": "4300", "debit": D("0"), "credit": D("100000")},
                {"account": "5000", "debit": D("60000"), "credit": D("0")},
                {"account": "2000", "debit": D("0"), "credit": D("60000")},
                {"account": "6000", "debit": D("10000"), "credit": D("0")},
                {"account": "2000", "debit": D("0"), "credit": D("10000")},
            ],
            branch=self.branch,
        )

    def test_gross_profit_counts_revenue_once(self):
        report = income_statement(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))
        self.assertEqual(report["revenue"], "100000.00")
        self.assertEqual(report["cogs"], "60000.00")
        # مجمل الربح = 100,000 − 60,000، لا 200,000 − 60,000.
        self.assertEqual(report["gross_profit"], "40000.00")
        self.assertEqual(report["net_income"], "30000.00")

        sections = {section["key"]: section for section in report["sections"]}
        # مجموع سطور كل بند يساوي إجماليه — لا سطر محسوب مرتين.
        # تقسيم المصروفات (٢٨/١٢): «other_expenses» بقى أربع مجموعات.
        group_keys = ("selling_expenses", "admin_expenses", "depreciation_expense", "misc_expenses")
        for key in ("activity_revenue", "cogs", *group_keys):
            lines_total = sum((D(line["balance"]) for line in sections[key]["lines"]), D("0"))
            # مقارنة رقمية: Decimal("0") == Decimal("0.00")، والتنسيق مش موضوع الاختبار.
            self.assertEqual(lines_total, D(sections[key]["total"]), key)
        # مجموع المجموعات = إجمالي المصروفات القديم بالقرش.
        groups_total = sum((D(sections[key]["total"]) for key in group_keys), D("0"))
        self.assertEqual(groups_total, D(report["other_expenses"]))
        # ومجموع الأقسام (إيراد − تكلفة − مصروفات) = صافي الدخل.
        sections_total = D(report["revenue"]) - D(report["cogs"]) - groups_total
        self.assertEqual(str(sections_total), report["net_income"])
