"""٢٨/١٢ — قائمة الدخل: المصروفات التشغيلية أربع مجموعات بمجموع مطابق بالقرش.

«other_expenses» كان بندًا واحدًا يكدّس كل مصروف غير مباشر. صار أربع
مجموعات: بيعية وتوزيعية · إدارية وعمومية · الإهلاك · أخرى. الشرط
الإلزامي: مجموع المجموعات الأربع = `other_expenses` الأصلي بالقرش، وكل
سطر حسابي في مجموعة واحدة فقط. الإهلاك يُقرأ من الحساب المربوط على
الأصل/فئته، وإلا فالحساب الافتراضي 6400 مع ملاحظة مُعلَنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from assets.models import AssetCategory
from reports.services import income_statement
from retail.tests import make_company

GROUP_KEYS = ("selling_expenses", "admin_expenses", "depreciation_expense", "misc_expenses")


class ExpenseSplitTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()

    def _post(self, pairs):
        """pairs: [(code, amount)] مدينة على حساب مصروف، والدائن 1100."""
        total = sum((amount for _, amount in pairs), Decimal("0"))
        lines = [
            {"account": get_account(self.company, code), "debit": amount, "credit": Decimal("0")}
            for code, amount in pairs
        ]
        lines.append({"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": total})
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد مصروفات اختبار",
            lines=lines,
            source_type="manual",
            source_id="1",
            created_by=self.user,
            branch=self.branch,
        )

    def _statement(self):
        return income_statement(self.company, self.today, self.today)

    def _post_full_set(self):
        self._post(
            [
                ("6000", Decimal("100.11")),
                ("6010", Decimal("50.22")),
                ("6100", Decimal("200.33")),
                ("6110", Decimal("30.44")),
                ("6200", Decimal("1000.55")),
                ("6210", Decimal("120.66")),
                ("6215", Decimal("40.77")),
                ("6400", Decimal("75.88")),
                ("6401", Decimal("25.99")),
                ("5790", Decimal("15.11")),
                ("6490", Decimal("5.05")),
            ]
        )

    def test_group_totals_sum_to_other_expenses_to_the_piaster(self):
        self._post_full_set()
        data = self._statement()
        groups = {key: Decimal(data[key]) for key in GROUP_KEYS}
        self.assertEqual(
            sum(groups.values(), Decimal("0")),
            Decimal(data["other_expenses"]),
            "مجموع المجموعات الأربع لازم يساوي other_expenses بالقرش",
        )
        # ولا قرش يتكرر: نفس المجاميع من بند «expense_groups» أيضًا.
        self.assertEqual(
            sum((Decimal(v) for v in data["expense_groups"].values()), Decimal("0")),
            Decimal(data["other_expenses"]),
        )

    def test_each_account_lands_in_its_group_by_code(self):
        self._post_full_set()
        data = self._statement()
        self.assertEqual(Decimal(data["selling_expenses"]), Decimal("230.77"))  # 6100 + 6110
        self.assertEqual(Decimal(data["admin_expenses"]), Decimal("1312.31"))  # 6000+6010+6200+6210+6215
        self.assertEqual(Decimal(data["depreciation_expense"]), Decimal("75.88"))  # 6400 افتراضيًا
        self.assertEqual(Decimal(data["misc_expenses"]), Decimal("46.15"))  # 6401 + 5790 + 6490

    def test_no_account_appears_in_two_groups(self):
        self._post_full_set()
        data = self._statement()
        seen = []
        for section in data["sections"]:
            if section["key"] in GROUP_KEYS:
                seen.extend(line["code"] for line in section["lines"])
        self.assertEqual(len(seen), len(set(seen)), "سطر حسابي مكرر في أكثر من مجموعة")

    def test_sections_carry_the_four_groups_with_matching_totals(self):
        self._post_full_set()
        data = self._statement()
        totals = {section["key"]: Decimal(section["total"]) for section in data["sections"]}
        for key in GROUP_KEYS:
            self.assertIn(key, totals)
            self.assertEqual(totals[key], Decimal(data[key]))
        # الترتيب: البيعية ثم الإدارية ثم الإهلاك ثم الأخرى — كما في القائمة.
        order = [section["key"] for section in data["sections"] if section["key"] in GROUP_KEYS]
        self.assertEqual(order, list(GROUP_KEYS))

    def test_mapped_depreciation_account_moves_into_depreciation_group(self):
        # فئة أصل ربطت حساب إهلاكها على 6401: الإهلاك يُقرأ من الربط لا من 6400.
        AssetCategory.objects.create(
            company=self.company,
            code="CAT-DEP",
            name_ar="فئة إهلاك مربوطة",
            depreciation_expense_account=get_account(self.company, "6401"),
        )
        self._post([("6401", Decimal("500.00")), ("6400", Decimal("70.00"))])
        data = self._statement()
        self.assertTrue(data["depreciation_mapped"])
        self.assertEqual(Decimal(data["depreciation_expense"]), Decimal("570.00"))
        self.assertEqual(Decimal(data["misc_expenses"]), Decimal("0.00"))
        note = {item["key"]: item for item in data["mapping_notes"]}["depreciation_expense"]
        self.assertTrue(note["mapped"])

    def test_unmapped_fallbacks_are_declared_not_hidden(self):
        # بلا ربط على فئة/صنف وبلا فئة أصل: كل بند يعلن أنه على الافتراضي.
        self._post([("6400", Decimal("10.00"))])
        data = self._statement()
        notes = {item["key"]: item for item in data["mapping_notes"]}
        self.assertFalse(notes["depreciation_expense"]["mapped"])
        self.assertIn("6400", notes["depreciation_expense"]["note_ar"])
        self.assertFalse(notes["activity_revenue"]["mapped"])
        self.assertIn("الافتراضية", notes["activity_revenue"]["note_ar"])
        self.assertFalse(notes["cogs"]["mapped"])
        self.assertIn("الافتراضية", notes["cogs"]["note_ar"])

    def test_net_income_unchanged_by_the_split(self):
        # الفصل عرضٌ لا حساب: الصافي = الإيراد − إجمالي المصروفات كما كان.
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="مبيعات اختبار",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            source_type="sales_invoice",
            source_id="1",
            created_by=self.user,
            branch=self.branch,
        )
        self._post([("6000", Decimal("300.00")), ("6100", Decimal("200.00"))])
        data = self._statement()
        self.assertEqual(Decimal(data["other_expenses"]), Decimal("500.00"))
        self.assertEqual(Decimal(data["net_income"]), Decimal("500.00"))
