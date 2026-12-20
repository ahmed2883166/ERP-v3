"""بنود الميزانية من شجرة الحسابات: كل حساب بمستواه ورصيده التراكمي.

ورقة الطباعة تعرض بنودًا لا إجماليات، بمستويات الشجرة (رئيسي → فرعي)،
وأي حساب يضيفه المستخدم يظهر تلقائيًا. الاختبار يتأكد أن:
- إجمالي كل مجموعة = مجموع سطورها الجذرية (بلا حساب الأبناء مرتين)،
- الرصيد التراكمي للحساب الرئيسي = رصيده + أرصدة فروعه،
- المستوى (level) يزيد واحدًا لكل فرع،
- الحسابات الصفرية موجودة ومعلَّمة is_zero (تخفيها الواجهة افتراضيًا)،
- إجماليات المجموعات تجمع إلى إجمالي الأصول والخصوم وحقوق الملكية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from accounting.tests import make_company
from reports.services import balance_sheet


class BalanceSheetSectionsTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.as_of = datetime.date(2026, 12, 31)

    def _journal(self, debit_code, credit_code, amount, day=15):
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, day),
            description="حركة اختبار",
            lines=[
                {"account": debit_code, "debit": Decimal(amount)},
                {"account": credit_code, "credit": Decimal(amount)},
            ],
        )

    def _sections(self):
        data = balance_sheet(self.company, self.as_of)
        return data, {section["key"]: section for section in data["sections"]}

    def test_sections_come_from_the_account_tree(self):
        ChartOfAccount.objects.filter(company=self.company, code="1000").update(statement_class="CURRENT_ASSET")
        ChartOfAccount.objects.filter(company=self.company, code="1200").update(statement_class="CURRENT_ASSET")
        ChartOfAccount.objects.filter(company=self.company, code="2100").update(statement_class="CURRENT_LIABILITY")
        ChartOfAccount.objects.filter(company=self.company, code="3000").update(statement_class="EQUITY")
        self._journal("1200", "2100", "1000")
        self._journal("1000", "3000", "500")

        data, sections = self._sections()
        # المجموعات تظهر بمجرد وجود حساب مصنَّف فيها (المجموعة الفارغة لا تُطبع).
        self.assertTrue({"current_assets", "current_liabilities", "equity"} <= set(sections))
        # إجمالي كل مجموعة = مجموع سطورها الجذرية فقط.
        for key, section in sections.items():
            roots = sum(Decimal(line["balance"]) for line in section["lines"] if line["level"] == 0)
            self.assertEqual(Decimal(section["total"]), roots, f"المجموعة {key} لا تساوي جذورها")
        inventory = [line for line in sections["current_assets"]["lines"] if line["code"] == "1200"]
        self.assertEqual(len(inventory), 1)
        self.assertEqual(Decimal(inventory[0]["balance"]), Decimal("1000"))
        self.assertTrue(inventory[0]["name"])
        self.assertEqual(Decimal(inventory[0]["debit"]), Decimal("1000"))
        self.assertEqual(Decimal(inventory[0]["credit"]), Decimal("0"))
        self.assertFalse(inventory[0]["is_zero"])
        # المجموعات تجمع إلى الإجماليات.
        assets_total = sum(
            Decimal(section["total"])
            for key, section in sections.items()
            if key in ("current_assets", "non_current_assets", "assets", "unclassified_assets")
        )
        self.assertEqual(assets_total, Decimal(data["assets"]))
        liabilities_total = sum(
            Decimal(section["total"])
            for key, section in sections.items()
            if key in ("current_liabilities", "non_current_liabilities", "liabilities")
        )
        self.assertEqual(liabilities_total, Decimal(data["liabilities"]))
        self.assertEqual(Decimal(sections["equity"]["total"]), Decimal(data["equity"]))

    def test_parent_line_carries_children_balance_and_level(self):
        ChartOfAccount.objects.filter(company=self.company, code="1200").update(statement_class="CURRENT_ASSET")
        ChartOfAccount.objects.filter(company=self.company, code="1000").update(statement_class="CURRENT_ASSET")
        ChartOfAccount.objects.filter(company=self.company, code="3000").update(statement_class="EQUITY")
        # حساب فرعي تحت 1200: 1201 مخزون مواد.
        ChartOfAccount.objects.create(
            company=self.company,
            code="1201",
            name_ar="مخزون مواد خام",
            kind="asset",
            parent=ChartOfAccount.objects.get(company=self.company, code="1200"),
            statement_class="CURRENT_ASSET",
        )
        self._journal("1201", "3000", "300")
        data, sections = self._sections()
        lines = {line["code"]: line for line in sections["current_assets"]["lines"]}
        self.assertEqual(lines["1201"]["level"], 1)
        self.assertEqual(lines["1200"]["level"], 0)
        # الرئيسي يحمل مجموع فرعه.
        self.assertEqual(Decimal(lines["1200"]["balance"]), Decimal("300"))
        self.assertEqual(Decimal(sections["current_assets"]["total"]), Decimal("300"))
        self.assertEqual(Decimal(data["assets"]), Decimal("300"))

    def test_zero_accounts_are_flagged_not_dropped(self):
        self._journal("1200", "2100", "700")
        data, sections = self._sections()
        zeros = [line for section in sections.values() for line in section["lines"] if line["is_zero"]]
        self.assertTrue(zeros, "الحسابات الصفرية لازم تكون موجودة ومعلَّمة")
        for line in zeros:
            self.assertEqual(Decimal(line["balance"]), Decimal("0"))

    def test_unclassified_account_still_appears_and_sheet_reconciles(self):
        # حساب جديد بلا تصنيف صريح وله رصيد: لازم يظهر في الورقة، ومجموع
        # سطور الميزانية (بأرصدتها الذاتية) يساوي ميزان المراجعة بالقرش.
        ChartOfAccount.objects.create(
            company=self.company,
            code="1299",
            name_ar="حساب غير مصنف",
            kind="asset",
        )
        self._journal("1299", "2100", "250")
        data, sections = self._sections()
        codes = [line["code"] for section in sections.values() for line in section["lines"]]
        self.assertIn("1299", codes, "حساب له رصيد اختفى من الورقة")
        line = next(line for section in sections.values() for line in section["lines"] if line["code"] == "1299")
        self.assertEqual(Decimal(line["balance"]), Decimal("250"))
        # مجموع الأرصدة الذاتية لكل السطور = صافي الميزان لكل نوع.
        from accounting.services import trial_balance

        tb = {row["code"]: Decimal(row["balance"]) for row in trial_balance(self.company, date_to=self.as_of)["rows"]}
        sheet_assets = sum(
            Decimal(line["balance"])
            for key, section in sections.items()
            if key in ("current_assets", "non_current_assets", "assets", "unclassified_assets")
            for line in section["lines"]
            if line["level"] == 0
        )
        tb_assets = sum(value for code, value in tb.items() if code.startswith("1"))
        self.assertEqual(sheet_assets, tb_assets, "الورقة لا تساوي ميزان المراجعة في الأصول")
        self.assertEqual(Decimal(data["assets"]), tb_assets)

    def test_asset_line_carries_its_contra_from_asset_category(self):
        # الربط من فئات الأصول: الأصل 1410 ومجمعه 1490 مربوطان بفئة.
        from assets.models import AssetCategory

        cost, _ = ChartOfAccount.objects.get_or_create(
            company=self.company, code="1400", defaults={"name_ar": "أصول ثابتة", "kind": "asset"}
        )
        accum, _ = ChartOfAccount.objects.get_or_create(
            company=self.company, code="1490", defaults={"name_ar": "مجمع إهلاك أصول ثابتة", "kind": "asset"}
        )
        AssetCategory.objects.create(
            company=self.company,
            code="VEH",
            name_ar="سيارات",
            asset_account=cost,
            accumulated_depreciation_account=accum,
        )
        self._journal("1400", "3000", "1000")
        self._journal("6000", "1490", "150")
        data, sections = self._sections()
        lines = {line["code"]: line for section in sections.values() for line in section["lines"]}
        self.assertEqual(lines["1400"]["contra_codes"], ["1490"])
        self.assertEqual(lines["1490"]["contra_of"], "1400")
        # صافي الأصل = التكلفة − المجمع، وصافي المجموعة = مجموع الصوافي.
        net = Decimal(lines["1400"]["balance"]) + Decimal(lines["1490"]["balance"])
        self.assertEqual(net, Decimal("850"))
        non_current = sections.get("non_current_assets") or sections.get("unclassified_assets")
        self.assertEqual(Decimal(non_current["net_total"]), Decimal("850"))
        self.assertEqual(Decimal(data["assets"]), Decimal("850"))
