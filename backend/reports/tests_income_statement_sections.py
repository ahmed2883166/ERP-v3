"""بنود قائمة الدخل في الـAPI: كل حساب بسطر تحت بنده.

ورقة الطباعة تعرض بنودًا لا إجماليات. الاختبار يتأكد أن مجموع إجماليات
البنود (مع فائض الجرد) يساوي صافي الربح، وأن كل سطر تابع لبنده الصحيح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from accounting.tests import make_company
from reports.services import income_statement


class IncomeStatementSectionsTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.start = datetime.date(2026, 1, 1)
        self.end = datetime.date(2026, 12, 31)

    def _journal(self, debit_code, credit_code, amount):
        # الخزينة (1000) بتبدأ برصيد صفر في هذا الاختبار، فأي ترحيل عليها
        # بينزل تحت الصفر. التأكيد هنا صريح لأن الغرض قياس بنود قائمة الدخل
        # لا اختبار حاجز الرصيد السالب (له اختباراته في treasury).
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 15),
            description="حركة اختبار",
            lines=[
                {"account": debit_code, "debit": Decimal(amount)},
                {"account": credit_code, "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
        )

    EXPENSE_GROUP_KEYS = (
        "selling_expenses",
        "admin_expenses",
        "depreciation_expense",
        "misc_expenses",
    )

    def _expense_groups_total(self, sections):
        """مجموع مجموعات المصروفات الأربع = «other_expenses» القديم بالقرش."""
        return sum((Decimal(sections[key]["total"]) for key in self.EXPENSE_GROUP_KEYS), Decimal("0"))

    def test_expense_groups_are_the_sections_and_add_up(self):
        self._journal("6000", "1000", "250")  # إداري
        self._journal("6100", "1000", "150")  # بيعي
        data = income_statement(self.company, self.start, self.end)
        sections = {section["key"]: section for section in data["sections"]}
        self.assertEqual(self._expense_groups_total(sections), Decimal("400"))
        self.assertEqual(Decimal(data["other_expenses"]), Decimal("400"))
        self.assertEqual(Decimal(data["expense_groups"]["admin_expenses"]), Decimal("250"))
        self.assertEqual(Decimal(data["expense_groups"]["selling_expenses"]), Decimal("150"))
        # مجموع الأقسام كلها = صافي الدخل (مفيش قسم محسوب مرتين ولا ناقص).
        self.assertEqual(Decimal(data["net_income"]), Decimal("-400"))

    def test_section_totals_add_up_to_net_income(self):
        self._journal("1000", "4000", "1000")  # إيراد
        self._journal("6000", "1000", "400")  # مصروف
        data = income_statement(self.company, self.start, self.end)
        sections = {section["key"]: section for section in data["sections"]}
        # كل بند: إجماليه = مجموع سطوره.
        for key, section in sections.items():
            total = sum(Decimal(line["balance"]) for line in section["lines"])
            self.assertEqual(Decimal(section["total"]), total, f"البند {key} لا يساوي مجموع سطوره")
        # الإيراد والمصروف ظاهران بسطورهما لا كإجمالي فقط.
        self.assertEqual(len(sections["activity_revenue"]["lines"]), 1)
        self.assertEqual(sections["activity_revenue"]["lines"][0]["code"], "4000")
        # تقسيم المصروفات (٢٨/١٢): «other_expenses» مابقاش بندًا واحدًا — بقى
        # أربع مجموعات (بيعية · إدارية · إهلاك · أخرى). الحارس الأهم:
        # مجموع المجموعات = الإجمالي القديم بالقرش.
        groups_total = self._expense_groups_total(sections)
        self.assertEqual(groups_total, Decimal("400"))
        self.assertEqual(groups_total, Decimal(data["other_expenses"]))
        # الإيرادات − بنود التكلفة والمصروفات (+ فائض الجرد) = صافي الربح.
        # ق-8: إيرادات النشاط + الإيرادات الأخرى (أسفل المجمل) هما الإيراد.
        revenue_total = Decimal(sections["activity_revenue"]["total"]) + Decimal(sections["other_revenue"]["total"])
        cost_total = sum(
            Decimal(section["total"])
            for key, section in sections.items()
            if key not in ("activity_revenue", "other_revenue", "stock_surplus")
        )
        surplus = Decimal(sections["stock_surplus"]["total"]) if "stock_surplus" in sections else Decimal("0")
        self.assertEqual(revenue_total - cost_total + surplus, Decimal(data["net_income"]))

    def test_cogs_account_goes_to_its_own_section(self):
        self._journal("1000", "4000", "1000")
        self._journal("5000", "1000", "300")  # تكلفة بضاعة مباعة
        data = income_statement(self.company, self.start, self.end)
        sections = {section["key"]: section for section in data["sections"]}
        self.assertIn("5000", [line["code"] for line in sections["cogs"]["lines"]])
        self.assertEqual(Decimal(sections["cogs"]["total"]), Decimal("300"))
        self.assertEqual(self._expense_groups_total(sections), Decimal("0"))
        self.assertEqual(self._expense_groups_total(sections), Decimal(data["other_expenses"]))
