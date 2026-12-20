"""تصنيف القوائم على الحساب (statement_class) بدل الاسم والكود.

قرار أحمد (٢٠/١٢/٢٠٢٦): الاعتماد على اسم الحساب («قرض») مش تصنيف
محاسبي، و«كل أصل مش تحت 1400 = متداول» بيحط الأصول غير الملموسة في
السيولة. الحقل صريح، وNULL يعني القاعدة الاسمية الموسّعة: كلمة مدة
صريحة («طويلة الأجل»/«قصيرة الأجل») قاطعة، وكلمات التمويل (مرابحة،
إجارة منتهية بالتمليك، صكوك، تسهيلات، تمويل، قرض) تصنّف غير متداول
تقديرًا حتى يؤكده المستخدم.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import balance_sheet, financial_ratios
from retail.tests import make_company


class StatementClassTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        for code, name, kind in (
            ("2400", "تمويل بنكي", "liability"),
            ("1500", "أصول غير ملموسة", "asset"),
            ("1350", "مقدم مخصص", "asset"),
        ):
            account, _ = ChartOfAccount.objects.get_or_create(
                company=self.company, code=code, defaults={"name_ar": name, "kind": kind}
            )
            account.name_ar = name
            account.kind = kind
            account.statement_class = None
            account.save(update_fields=["name_ar", "kind", "statement_class"])
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_from,
            description="تكوين",
            lines=[
                {"account": "1000", "debit": Decimal("62000"), "credit": Decimal("0")},
                {"account": "1500", "debit": Decimal("30000"), "credit": Decimal("0")},
                {"account": "1350", "debit": Decimal("12000"), "credit": Decimal("0")},
                {"account": "2400", "debit": Decimal("0"), "credit": Decimal("50000")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("54000")},
            ],
            source_type="opening_entry",
            source_id="SC-OPEN",
        )

    def _components(self):
        return financial_ratios(self.company, self.date_from, self.date_to, self.date_from.year - 1)["components"]

    def _classify(self, code, value):
        ChartOfAccount.objects.filter(company=self.company, code=code).update(statement_class=value)

    def test_null_class_keeps_the_old_numbers(self):
        # «تمويل بنكي» بلا تصنيف صريح: كلمة تمويل تصنيفها **تقديري**،
        # فلا تحرّك رقمًا — الحساب يبقى خصمًا متداولًا كما كانت القاعدة
        # القديمة تحسبه، ويتعلّم «تقديري» حتى يؤكده المستخدم.
        components = self._components()
        self.assertEqual(components["current_liabilities"], "50000.00")
        self.assertEqual(components["non_current_liabilities"], "0.00")
        self.assertEqual(components["current_assets"], "104000.00")
        self.assertEqual(components["non_current_assets"], "0.00")
        self.assertEqual(components["total_assets"], "104000.00")

    def test_non_current_liability_class_moves_bank_financing_out_of_current(self):
        self._classify("2400", ChartOfAccount.StatementClass.NON_CURRENT_LIABILITY)
        components = self._components()
        self.assertEqual(components["non_current_liabilities"], "50000.00")
        self.assertEqual(components["current_liabilities"], "0.00")
        self.assertEqual(components["total_liabilities"], "50000.00")
        ratios = {
            r["key"]: r["value"]
            for r in financial_ratios(self.company, self.date_from, self.date_to, self.date_from.year - 1)["ratios"]
        }
        self.assertIsNone(ratios["current_ratio"])

    def test_non_current_asset_class_removes_intangible_from_liquidity(self):
        self._classify("1500", ChartOfAccount.StatementClass.NON_CURRENT_ASSET)
        components = self._components()
        self.assertEqual(components["current_assets"], "74000.00")
        self.assertEqual(components["non_current_assets"], "30000.00")
        self.assertEqual(components["total_assets"], "104000.00")
        split = balance_sheet(self.company, self.date_to)["statement_split"]
        self.assertEqual(split["current_assets"], "74000.00")
        self.assertEqual(split["non_current_assets"], "30000.00")
        self.assertEqual(split["current_liabilities"], "50000.00")
