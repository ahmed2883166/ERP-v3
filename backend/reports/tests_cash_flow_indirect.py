"""قائمة التدفقات النقدية بالطريقة غير المباشرة: دورة كاملة، مطابقة، وفرق."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import post_journal, seed_default_chart
from assets.tests import AssetsTestBase
from core.test_support import open_rollover_periods
from core.services import create_company_with_setup

from .services import cash_flow, cash_flow_indirect


class CashFlowIndirectTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة التدفقات غير المباشرة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = timezone.localdate()
        self.counter = 0

    def _entry(self, lines):
        from accounting.services import get_account

        self.counter += 1
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description=f"قيد اختبار {self.counter}",
            lines=[
                {"account": get_account(self.company, code), "debit": Decimal(debit), "credit": Decimal(credit)}
                for code, debit, credit in lines
            ],
            source_type="test",
            source_id=f"cfi-{self.counter}",
            branch=self.branch,
        )

    def _full_cycle(self):
        # تحصيل نقدي من عميل: 1000 نقدية / 4000 إيراد
        self._entry([("1000", "1000", "0"), ("4000", "0", "1000")])
        # شراء مخزون نقدًا: 1200 / 1000
        self._entry([("1200", "400", "0"), ("1000", "0", "400")])
        # إهلاك: 6400 / 1410
        self._entry([("6400", "100", "0"), ("1410", "0", "100")])
        # تخفيض مخزون لصافي القيمة البيعية: 5200 / 1200
        self._entry([("5200", "50", "0"), ("1200", "0", "50")])
        # بيع آجل: 1100 / 4000
        self._entry([("1100", "200", "0"), ("4000", "0", "200")])
        # شراء آجل: 1200 / 2000
        self._entry([("1200", "300", "0"), ("2000", "0", "300")])

    def test_full_cycle_numbers(self):
        self._full_cycle()
        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(payload["net_income"]), Decimal("1050.00"))
        adjustments = {row["key"]: Decimal(row["amount"]) for row in payload["adjustments"]}
        self.assertEqual(adjustments["depreciation"], Decimal("100.00"))
        self.assertEqual(adjustments["nrv_write_down"], Decimal("50.00"))
        self.assertEqual(adjustments["fx_differences"], Decimal("0.00"))
        self.assertEqual(adjustments["asset_disposal"], Decimal("0.00"))
        working = {row["key"]: Decimal(row["amount"]) for row in payload["working_capital"]}
        self.assertEqual(working["receivables"], Decimal("-200.00"))
        # مخزون: 650 رصيدًا − 50 تخفيض NRV مستبعد ← تغير نقدي 700
        self.assertEqual(working["inventory"], Decimal("-700.00"))
        self.assertEqual(working["payables"], Decimal("300.00"))
        self.assertEqual(Decimal(payload["operating"]["net"]), Decimal("600.00"))

    def test_both_methods_reconcile(self):
        self._full_cycle()
        indirect = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        direct = cash_flow(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(indirect["net_cash_flow"], direct["net_cash_flow"])
        self.assertEqual(indirect["direct_net_cash_flow"], direct["net_cash_flow"])
        self.assertEqual(Decimal(indirect["difference"]), Decimal("0.00"))
        self.assertTrue(indirect["reconciles"])
        # رصيد أول + صافي = رصيد آخر — نفس تحقق القائمة المباشرة.
        self.assertEqual(
            Decimal(indirect["opening_cash"]) + Decimal(indirect["net_cash_flow"]),
            Decimal(indirect["closing_cash"]),
        )

    def test_unclassified_difference_is_shown_not_hidden(self):
        self._full_cycle()
        # حركة نقدية مقابل حساب احتياطي **بلا تصنيف**: ليست تشغيلية ولا
        # استثمارية ولا تمويلية ولا تغير رأس مال عامل — يجب أن تظهر كفرق
        # غير مصنف. الحساب 3210 من الدليل الافتراضي لم يبق صالحًا لهذا
        # الفحص: صار يأخذ تصنيف EQUITY عند البذر (statement_class)، فيُحسب
        # تمويليًا في الطريقتين معًا ولا فرق أصلًا. الحساب هنا يُنشأ بلا
        # تصنيف عن قصد — نفس حال أي حساب قديم لم يُصنَّف بعد.
        from accounting.models import ChartOfAccount

        unclassified = ChartOfAccount.objects.create(
            company=self.company,
            code="3299",
            name_ar="احتياطي غير مصنّف",
            kind=ChartOfAccount.Kind.EQUITY,
        )
        # الحساب الجديد يأخذ تصنيفًا من نوعه واسمه عند الحفظ، فالتصنيف
        # يُمسح بعده ليُحاكي حسابًا قديمًا لم يُصنَّف (حال هجرة 0026):
        # هذا هو الحساب الوحيد الذي يبقى خارج كل مجموعة.
        ChartOfAccount.objects.filter(pk=unclassified.pk).update(statement_class=None, statement_class_estimated=False)
        self._entry([("1000", "500", "0"), ("3299", "0", "500")])
        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("500.00"))
        self.assertEqual(Decimal(payload["difference"]), Decimal("500.00"))
        self.assertFalse(payload["reconciles"])
        # المجموعان يبقيان متساويين: الفرق داخل القائمة نفسها.
        self.assertEqual(payload["net_cash_flow"], payload["direct_net_cash_flow"])

    # --- تصنيف الحسابات الفرعية والحسابات خارج الدليل الافتراضي ---------

    def _sub_account(self, code, parent_code, name):
        from accounting.models import ChartOfAccount
        from accounting.services import get_account

        parent = get_account(self.company, parent_code)
        return ChartOfAccount.objects.create(
            company=self.company, code=code, name_ar=name, kind=parent.kind, parent=parent
        )

    def test_sub_accounts_roll_into_their_parents(self):
        # حساب فرعي تحت العملاء، وحسابان تحت الموردين أحدهما تحت الآخر (عمق 3):
        # رصيد الحساب الفرعي يجب أن يدخل تغير رأس المال العامل مع جذره، لا أن
        # يسقط في «غير مصنف».
        self._sub_account("1101", "1100", "عملاء فرع طنطا")
        self._sub_account("2001", "2000", "موردون فرع طنطا")
        self._sub_account("2002", "2001", "موردون فرع المحلة")
        self._entry([("1101", "1000", "0"), ("4000", "0", "1000")])
        # الترحيل على حساب أب له أبناء صار مرفوضًا في نواة الترحيل
        # (منخفض ١، ٢٦/١٢): اللفّ على الجذر يُختبر من حساب فرعي بعمق ٣.
        self._entry([("1200", "300", "0"), ("2002", "0", "300")])
        self._entry([("1200", "200", "0"), ("2002", "0", "200")])

        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        working = {row["key"]: Decimal(row["amount"]) for row in payload["working_capital"]}
        self.assertEqual(working["receivables"], Decimal("-1000.00"))
        self.assertEqual(working["inventory"], Decimal("-500.00"))
        self.assertEqual(working["payables"], Decimal("500.00"))
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0.00"))
        self.assertTrue(payload["reconciles"])
        direct = cash_flow(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(payload["operating"]["net"], direct["operating"]["net"])

    def test_operating_accounts_outside_the_default_chart_are_classified(self):
        # 1156 و1420 أصلان تشغيليان و2220 التزام تشغيلي: ليست في الدليل
        # الافتراضي دائمًا (تُنشأ عند الحاجة) وكانت خارج مجموعات رأس المال
        # العامل، فيظهر تغيرها كفرق غير مصنف رغم أنه تشغيلي.
        from accounting.services import get_or_create_account

        for code in ("1156", "1420", "2220", "4220", "6220"):
            get_or_create_account(self.company, code)
        self._entry([("1156", "200", "0"), ("2210", "0", "200")])
        self._entry([("1420", "500", "0"), ("4220", "0", "500")])
        self._entry([("6220", "400", "0"), ("2220", "0", "400")])

        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        working = {row["key"]: Decimal(row["amount"]) for row in payload["working_capital"]}
        self.assertEqual(working["prepaid"], Decimal("-700.00"))
        self.assertEqual(working["accruals"], Decimal("600.00"))
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0.00"))
        self.assertTrue(payload["reconciles"])
        direct = cash_flow(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(payload["operating"]["net"], direct["operating"]["net"])

    def test_non_cash_sub_account_rolls_into_its_root(self):
        # تسوية الإهلاك تمشي على شجرة 6400 كذلك: مصروف إهلاك على حساب فرعي
        # يجب أن يظهر كتسوية غير نقدية لا كفرق غير مصنف. 6405 حر في الدليل
        # الافتراضي (مصروف مخصص المطالبات انتقل لـ6490)، فالتست ينشئه فرعيًا
        # تحت 6400 كما كان.
        self._sub_account("6405", "6400", "إهلاك آلات المصنع")
        self._entry([("6405", "100", "0"), ("1410", "0", "100")])

        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        adjustments = {row["key"]: Decimal(row["amount"]) for row in payload["adjustments"]}
        self.assertEqual(adjustments["depreciation"], Decimal("100.00"))
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0.00"))
        self.assertTrue(payload["reconciles"])


class CashFlowIndirectAssetAccountsTests(AssetsTestBase):
    """التسويات غير النقدية تُقرأ من حسابات فئات الأصول الفعلية.

    فئة الأصل تستطيع تحديد حساب مصروف إهلاك أو أرباح/خسائر استبعاد غير
    الافتراضي، والأصل يحتفظ بالحسابات التي رُحّل بها. اعتماد التقرير على
    6400/4210/6401 وحدها كان يجعل الإهلاك على حساب مخصص يقلّ به التدفق
    التشغيلي، وتُعامَل أرباح/خسائر الاستبعاد المخصصة كتدفق تشغيلي.
    """

    def _custom_account(self, code, name, kind):
        from accounting.models import ChartOfAccount

        return ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name, kind=kind)

    def _category_with(self, field, account, code="vehicle"):
        category = self._category(code)
        setattr(category, field, account)
        category.save(update_fields=[field])
        return category

    def _period(self):
        return datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)

    def test_custom_depreciation_account_is_added_back(self):
        from accounting.models import ChartOfAccount

        self._category_with(
            "depreciation_expense_account",
            self._custom_account("6410", "إهلاك السيارات", ChartOfAccount.Kind.EXPENSE),
        )
        self._fund(self.cash)
        data = self._create_asset(cost="120000", life=12, category="vehicle")
        self._acquire_cash(data["id"])
        self._run(year=2027, month=1)

        date_from, date_to = self._period()
        payload = cash_flow_indirect(self.company, date_from, date_to, branch=self.branch)
        adjustments = {row["key"]: Decimal(row["amount"]) for row in payload["adjustments"]}
        self.assertEqual(adjustments["depreciation"], Decimal("10000.00"))
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0.00"))
        self.assertTrue(payload["reconciles"])
        direct = cash_flow(self.company, date_from, date_to, branch=self.branch)
        self.assertEqual(payload["operating"]["net"], direct["operating"]["net"])

    def test_custom_disposal_accounts_are_investing_not_operating(self):
        from accounting.models import ChartOfAccount

        self._category_with(
            "disposal_loss_account",
            self._custom_account("6420", "خسائر استبعاد السيارات", ChartOfAccount.Kind.EXPENSE),
        )
        self._fund(self.cash)
        data = self._create_asset(cost="120000", life=12, category="vehicle")
        self._acquire_cash(data["id"])
        self._run(year=2027, month=1)
        from assets.models import Asset
        from assets.services import dispose_asset

        # القيمة الدفترية 110,000 والمتحصلات 90,000 ← خسارة 20,000 على 6420.
        dispose_asset(
            Asset.objects.get(pk=data["id"]),
            datetime.date(2027, 1, 31),
            Decimal("90000"),
            treasury_account_id=self.cash.id,
            user=self.user,
        )

        date_from, date_to = self._period()
        payload = cash_flow_indirect(self.company, date_from, date_to, branch=self.branch)
        adjustments = {row["key"]: Decimal(row["amount"]) for row in payload["adjustments"]}
        self.assertEqual(adjustments["asset_disposal"], Decimal("20000.00"))
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0.00"))
        self.assertTrue(payload["reconciles"])
        direct = cash_flow(self.company, date_from, date_to, branch=self.branch)
        self.assertEqual(payload["operating"]["net"], direct["operating"]["net"])
