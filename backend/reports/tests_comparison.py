"""اختبارات المرحلة 7: سنة المقارنة + التدفقات النقدية + النسب المالية.

تُبنى كل الأرقام من قيود مرحّلة مباشرة (post_journal) بتواريخ ثابتة في
يناير من السنة الحالية والسنة السابقة، حتى تكون المقارنة محسوبة لا مفسَّرة.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account, post_journal, reverse_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from treasury.models import TreasuryAccount
from reports.services import (
    balance_sheet,
    balance_sheet_comparison,
    cash_flow,
    cash_flow_comparison,
    financial_ratios,
    income_statement,
    income_statement_comparison,
    trial_balance_comparison,
)


# ساعة مثبتة بعد يناير: التستات بتقارن «يناير السنة الحالية» بفترة سابقة،
# والعكس لازم يقع في فترة تالية لشهر القيد. يوم أول يناير يصبح ١٠ يناير
# تاريخًا مستقبليًا، و`reverse_journal` يأخذ max(اليوم، تاريخ القيد) فيقع
# العكس في يناير نفسه ويصفر الشهر بدل ما يفضل كما وقع. الساعة المثبتة
# تجعل السيناريو اللي التست بيوصفه متحققًا في أي يوم تشغيل.
LATE_MARCH = datetime.date(datetime.date.today().year, 3, 31)


@override_settings(TEST_TODAY=LATE_MARCH)
class ComparisonTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.year = LATE_MARCH.year
        self.prior_year = self.year - 1
        create_fiscal_year(self.company, self.prior_year)
        self.jan_from = datetime.date(self.year, 1, 1)
        self.jan_to = datetime.date(self.year, 1, 31)
        self.prior_from = datetime.date(self.prior_year, 1, 1)
        self.prior_to = datetime.date(self.prior_year, 1, 31)

    def _post(self, entry_date, lines, source_type=""):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
            source_type=source_type,
        )

    def _sale(self, year, revenue, cogs):
        day = datetime.date(year, 1, 10)
        self._post(day, [("1100", revenue, 0), ("4000", 0, revenue)])
        self._post(day, [("5000", cogs, 0), ("1200", 0, cogs)])

    def test_income_statement_comparison_numbers(self):
        self._sale(self.year, "1000", "400")
        self._sale(self.prior_year, "800", "300")
        result = income_statement_comparison(self.company, self.jan_from, self.jan_to, self.prior_year)
        self.assertEqual(result["prior_date_from"], str(self.prior_from))
        comp = result["comparison"]
        self.assertEqual(comp["revenue"]["current"], "1000.00")
        self.assertEqual(comp["revenue"]["prior"], "800.00")
        self.assertEqual(comp["revenue"]["variance"], "200.00")
        self.assertEqual(comp["revenue"]["change_pct"], "25.00")
        self.assertEqual(comp["net_income"]["current"], "600.00")
        self.assertEqual(comp["net_income"]["prior"], "500.00")
        self.assertEqual(comp["net_income"]["variance"], "100.00")
        self.assertEqual(comp["net_income"]["change_pct"], "20.00")
        self.assertEqual(comp["gross_profit"]["current"], "600.00")

    def test_income_statement_comparison_zero_prior_pct_is_null(self):
        self._sale(self.year, "1000", "400")
        result = income_statement_comparison(self.company, self.jan_from, self.jan_to, self.prior_year)
        # لا مبيعات في السنة السابقة: الفرق موجود ونسبة التغير None لا خطأ.
        self.assertEqual(result["comparison"]["revenue"]["prior"], "0.00")
        self.assertIsNone(result["comparison"]["revenue"]["change_pct"])

    def test_balance_sheet_comparison(self):
        self._post(datetime.date(self.prior_year, 1, 10), [("1000", "5000", 0), ("3000", 0, "5000")])
        self._post(datetime.date(self.year, 1, 10), [("1100", "1000", 0), ("4000", 0, "1000")])
        result = balance_sheet_comparison(self.company, self.jan_to, self.prior_year)
        self.assertTrue(result["current"]["balanced"])
        self.assertTrue(result["prior"]["balanced"])
        comp = result["comparison"]
        self.assertEqual(comp["assets"]["current"], "6000.00")
        self.assertEqual(comp["assets"]["prior"], "5000.00")
        self.assertEqual(comp["assets"]["variance"], "1000.00")
        self.assertEqual(comp["assets"]["change_pct"], "20.00")
        self.assertEqual(comp["total_equity"]["current"], "6000.00")
        self.assertEqual(comp["total_equity"]["prior"], "5000.00")
        self.assertEqual(comp["difference"]["current"], "0.00")

    def test_trial_balance_comparison(self):
        self._post(datetime.date(self.year, 1, 10), [("1000", "1000", 0), ("3000", 0, "1000")])
        self._post(datetime.date(self.prior_year, 1, 10), [("1000", "700", 0), ("3000", 0, "700")])
        result = trial_balance_comparison(self.company, self.jan_from, self.jan_to, self.prior_year)
        rows = {r["code"]: r for r in result["rows"]}
        # رصيد ميزان يناير تراكمي (افتتاحي + حركة الشهر): قيد السنة
        # السابقة (700) رُحّل بعد قيد السنة الحالية، فأُعيد حساب
        # افتتاح يناير الحالي — الرصيد 1700 لا 1000 (كان اعتمادًا على
        # الافتتاح القديم قبل إصلاح الأرصدة المخزّنة الرجعية).
        self.assertEqual(rows["1000"]["balance"], "1700.00")
        self.assertEqual(rows["1000"]["prior_balance"], "700.00")
        self.assertEqual(rows["1000"]["variance"], "1000.00")
        self.assertEqual(rows["3000"]["balance"], "-1700.00")
        self.assertEqual(rows["3000"]["prior_balance"], "-700.00")
        self.assertEqual(rows["3000"]["variance"], "-1000.00")
        self.assertEqual(result["totals"]["debit"], "1000.00")
        self.assertEqual(result["totals"]["prior_debit"], "700.00")

    def _cash_scenario(self):
        # رصيد افتتاحي 1 يناير (خارج الفترة)، ثم 3 حركات داخل الفترة.
        self._post(datetime.date(self.year, 1, 1), [("1000", "2000", 0), ("3000", 0, "2000")])
        self._post(datetime.date(self.year, 1, 5), [("1000", "500", 0), ("1100", 0, "500")])
        self._post(datetime.date(self.year, 1, 6), [("2000", "200", 0), ("1000", 0, "200")])
        self._post(datetime.date(self.year, 1, 7), [("1400", "800", 0), ("1000", 0, "800")])

    def test_cash_flow_direct(self):
        self._cash_scenario()
        result = cash_flow(self.company, datetime.date(self.year, 1, 2), self.jan_to)
        self.assertEqual(result["operating"]["inflows"], "500.00")
        self.assertEqual(result["operating"]["outflows"], "200.00")
        self.assertEqual(result["operating"]["net"], "300.00")
        self.assertEqual(result["investing"]["net"], "-800.00")
        self.assertEqual(result["financing"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-500.00")
        self.assertEqual(result["opening_cash"], "2000.00")
        self.assertEqual(result["closing_cash"], "1500.00")
        # التحقق الذاتي: أول + صافي = آخر.
        self.assertEqual(result["check_difference"], "0.00")

    def test_cash_flow_includes_treasury_linked_custom_cash_account(self):
        custom = ChartOfAccount.objects.create(
            company=self.company, code="1030", name_ar="نقدية مخصصة", kind=ChartOfAccount.Kind.ASSET
        )
        TreasuryAccount.objects.create(company=self.company, name="خزينة مخصصة", account=custom)
        self._post(datetime.date(self.year, 1, 5), [("1030", "5000", 0), ("1100", 0, "5000")])
        self._post(datetime.date(self.year, 1, 6), [("2000", "2000", 0), ("1030", 0, "2000")])
        result = cash_flow(self.company, self.jan_from, self.jan_to)
        self.assertEqual(result["net_cash_flow"], "3000.00")
        self.assertEqual(result["closing_cash"], "3000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_cash_flow_mixed_journal_split_by_counterpart(self):
        """قيد مختلط: نقدية مدين 1000 مقابل أصل ثابت 600 + إيراد 400 —
        يُقسَّم 600 استثمارية و400 تشغيلية لا يُصنَّف كتدفق واحد."""
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1000", "1000", 0), ("1400", 0, "600"), ("4000", 0, "400")])
        result = cash_flow(self.company, self.jan_from, self.jan_to)
        self.assertEqual(result["investing"]["inflows"], "600.00")
        self.assertEqual(result["operating"]["inflows"], "400.00")
        self.assertEqual(result["investing"]["net"], "600.00")
        self.assertEqual(result["operating"]["net"], "400.00")
        self.assertEqual(result["financing"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "1000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_cash_flow_custom_child_account_inherits_parent_section(self):
        """حساب مخصص تابع لأصل ثابت (1401 تحت 1400) يُصنَّف استثماريًا،
        وتابع لرأس المال (3001 تحت 3000) تمويليًا — لا يُستبعدان من
        قسميهما لمجرد أن كوديهما غير مدرجين في المجموعة الثابتة."""
        asset_1400 = ChartOfAccount.objects.get(company=self.company, code="1400")
        equity_3000 = ChartOfAccount.objects.get(company=self.company, code="3000")
        ChartOfAccount.objects.create(
            company=self.company, code="1401", name_ar="معدات مخصصة", kind=ChartOfAccount.Kind.ASSET, parent=asset_1400
        )
        ChartOfAccount.objects.create(
            company=self.company,
            code="3001",
            name_ar="رأس مال مخصص",
            kind=ChartOfAccount.Kind.EQUITY,
            parent=equity_3000,
        )
        day = datetime.date(self.year, 1, 10)
        # الخزينة صفر قبل القيدين، فالترحيل يحتاج تأكيد السالب الصريح.
        for lines in ([("1401", "800", 0), ("1000", 0, "800")], [("1000", "500", 0), ("3001", 0, "500")]):
            post_journal(
                company=self.company,
                entry_date=day,
                description="قيد اختبار",
                lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        result = cash_flow(self.company, self.jan_from, self.jan_to)
        self.assertEqual(result["investing"]["net"], "-800.00")
        self.assertEqual(result["financing"]["net"], "500.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-300.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_cash_flow_comparison(self):
        self._cash_scenario()
        self._post(datetime.date(self.prior_year, 1, 5), [("1000", "100", 0), ("4000", 0, "100")])
        result = cash_flow_comparison(self.company, datetime.date(self.year, 1, 2), self.jan_to, self.prior_year)
        comp = result["comparison"]
        self.assertEqual(comp["operating"]["current"], "300.00")
        self.assertEqual(comp["operating"]["prior"], "100.00")
        self.assertEqual(comp["operating"]["variance"], "200.00")
        self.assertEqual(comp["operating"]["change_pct"], "200.00")
        self.assertEqual(comp["net_cash_flow"]["current"], "-500.00")
        self.assertEqual(comp["net_cash_flow"]["prior"], "100.00")
        self.assertEqual(comp["net_cash_flow"]["variance"], "-600.00")

    def test_ratios_worked_example(self):
        """مثال محسوب باليد على متوسط أول وآخر الفترة.

        أرصدة أول الفترة (1 يناير): مخزون 1000 (قيد افتتاحي عام)، نقدية
        4000 (افتتاحي خزينة) — حقوق ملكية 5000. نشاط يناير: شراء مخزون
        آجل 9000، بيع آجل 12000 بتكلفة بضاعة 1000.
        آخر الفترة: مخزون 9000، عملاء 12000، موردون 9000، نقدية 4000،
        أصول 25000، حقوق ملكية 16000 (5000 + ربح 11000).
        المتوسطات: مخزون 5000، عملاء 6000، موردون 4500، أصول 15000،
        حقوق ملكية 10500.
        """
        self._post(self.jan_from, [("1200", "1000", 0), ("3100", 0, "1000")], source_type="opening_entry")
        self._post(self.jan_from, [("1000", "4000", 0), ("3100", 0, "4000")], source_type="treasury_opening")
        self._post(datetime.date(self.year, 1, 3), [("1200", "9000", 0), ("2000", 0, "9000")])
        self._post(datetime.date(self.year, 1, 10), [("1100", "12000", 0), ("4000", 0, "12000")])
        self._post(datetime.date(self.year, 1, 10), [("5000", "1000", 0), ("1200", 0, "1000")])
        result = financial_ratios(self.company, self.jan_from, self.jan_to, self.prior_year)
        ratios = {r["key"]: r for r in result["ratios"]}
        averaging = result["averaging"]
        # النسب صارت ١٦: أُضيفت معدلات الدوران الثلاثة (المخزون، الذمم
        # المدينة، الذمم الدائنة) بعد كتابة التست على ١٣.
        self.assertEqual(len(result["ratios"]), 16)
        # آخر الفترة كما كانت: أصول متداولة 25000، حقوق ملكية 16000.
        self.assertEqual(result["components"]["current_assets"], "25000.00")
        self.assertEqual(result["components"]["total_equity"], "16000.00")
        # رصيد أول الفترة موجود (قيود 1 يناير الافتتاحية) ← المتوسط مستخدم.
        self.assertTrue(averaging["used"])
        self.assertIsNone(averaging["note_ar"])
        self.assertEqual(
            averaging["components"]["inventory"],
            {"opening": "1000.00", "closing": "9000.00", "average": "5000.00"},
        )
        self.assertEqual(
            averaging["components"]["payables"],
            {"opening": "0.00", "closing": "9000.00", "average": "4500.00"},
        )
        # السيولة والمديونية على رصيد آخر الفترة.
        self.assertEqual(ratios["current_ratio"]["value"], "2.7778")
        self.assertEqual(ratios["quick_ratio"]["value"], "1.7778")
        self.assertEqual(ratios["debt_to_equity"]["value"], "0.5625")
        self.assertEqual(ratios["debt_to_assets"]["value"], "0.3600")
        self.assertEqual(ratios["current_ratio"]["basis_ar"], "رصيد آخر الفترة")
        # الربحية من قائمة الدخل.
        self.assertEqual(ratios["gross_margin"]["value"], "0.9167")
        self.assertEqual(ratios["net_margin"]["value"], "0.9167")
        # العائد على متوسط الأصول (11000 ÷ 15000) ومتوسط حقوق الملكية (÷ 10500).
        self.assertEqual(ratios["roa"]["value"], "0.7333")
        self.assertEqual(ratios["roe"]["value"], "1.0476")
        self.assertEqual(ratios["roa"]["basis_ar"], "متوسط أول وآخر الفترة")
        self.assertEqual(ratios["roe"]["basis_ar"], "متوسط أول وآخر الفترة")
        # 31 يومًا: تحصيل 6000/12000، مخزون 5000/1000، سداد 4500/9000.
        # مقام السداد هو المشتريات (تكلفة 1000 + مخزون آخر 9000 - أول 1000
        # = 9000) لا تكلفة المبيعات 1000، وإلا ظهر السداد 139.5 يومًا.
        self.assertEqual(ratios["receivables_days"]["value"], "15.5000")
        self.assertEqual(ratios["inventory_days"]["value"], "155.0000")
        self.assertEqual(ratios["payables_days"]["value"], "15.5000")
        self.assertEqual(ratios["inventory_days"]["basis_ar"], "متوسط أول وآخر الفترة")
        # لا نشاط في السنة السابقة: كل قيم المقارنة None، وأساسها إعلان
        # غياب الرصيد الافتتاحي لا رقم مضلل.
        self.assertIsNone(ratios["current_ratio"]["prior_value"])
        self.assertIsNone(ratios["gross_margin"]["prior_value"])
        self.assertIsNone(ratios["current_ratio"]["change"])
        self.assertFalse(averaging["prior_used"])
        self.assertEqual(ratios["inventory_days"]["prior_basis_ar"], "رصيد آخر الفترة (لا رصيد افتتاحي)")

    def test_ratios_average_balances_swing_matters(self):
        """تقلب الرصيد داخل الفترة: مخزون 1000 في أول السنة و9000 في
        آخرها. المتوسط 5000 فلا تتضخم أيام المخزون، وهو الفرق الذي كان
        يضيع حين كان الأساس رصيد آخر الفترة وحده (9000)."""
        year_from = datetime.date(self.year, 1, 1)
        year_to = datetime.date(self.year, 12, 31)
        days = (year_to - year_from).days + 1
        self._post(year_from, [("1200", "1000", 0), ("3100", 0, "1000")], source_type="opening_entry")
        # مشتريات آجلة 9000 ثم تكلفة بضاعة 1000 ← مخزون آخر السنة 9000.
        self._post(datetime.date(self.year, 6, 15), [("1200", "9000", 0), ("2000", 0, "9000")])
        self._post(datetime.date(self.year, 11, 20), [("5000", "1000", 0), ("1200", 0, "1000")])
        result = financial_ratios(self.company, year_from, year_to, self.prior_year)
        ratios = {r["key"]: r for r in result["ratios"]}
        self.assertEqual(result["days"], days)
        # الطريقة القديمة: رصيد آخر الفترة وحده.
        closing_based = (
            Decimal(result["components"]["inventory"]) / Decimal(result["components"]["cogs"]) * days
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(closing_based, Decimal("3285.0000"))
        # الطريقة الصحيحة: متوسط (1000 + 9000) ÷ 2 = 5000.
        self.assertEqual(ratios["inventory_days"]["value"], "1825.0000")
        self.assertEqual(result["averaging"]["components"]["inventory"]["average"], "5000.00")

    def test_ratios_without_opening_balance_use_closing_and_say_so(self):
        """بلا رصيد افتتاحي (أول فترة للشركة) لا متوسط: نصف الفترة صفر
        فالمتوسط يخفض النسبة للنصف. الأساس هنا رصيد آخر الفترة وحده،
        والتقرير يعلن ذلك صراحة."""
        self._sale(self.year, "1000", "400")
        result = financial_ratios(self.company, self.jan_from, self.jan_to, self.prior_year)
        ratios = {r["key"]: r for r in result["ratios"]}
        self.assertFalse(result["averaging"]["used"])
        self.assertIn("استُخدم رصيد آخر الفترة", result["averaging"]["note_ar"])
        self.assertEqual(ratios["inventory_days"]["basis_ar"], "رصيد آخر الفترة (لا رصيد افتتاحي)")
        self.assertEqual(ratios["roa"]["basis_ar"], "رصيد آخر الفترة (لا رصيد افتتاحي)")
        # الأساس رصيد آخر الفترة: عملاء 1000 ÷ إيراد 1000 × 31.
        self.assertEqual(ratios["receivables_days"]["value"], "31.0000")
        self.assertEqual(result["averaging"]["components"]["receivables"]["average"], "1000.00")

    def test_ratios_zero_denominator(self):
        # شركة بلا أي قيود: كل النسب None — لا قسمة على صفر ولا خطأ.
        result = financial_ratios(self.company, self.jan_from, self.jan_to, self.prior_year)
        for ratio in result["ratios"]:
            self.assertIsNone(ratio["value"], ratio["key"])
            self.assertIsNone(ratio["prior_value"], ratio["key"])
            self.assertIsNone(ratio["change"], ratio["key"])

    def test_draft_journals_excluded(self):
        self._sale(self.year, "1000", "400")
        draft = JournalEntry.objects.create(
            company=self.company,
            number="JE-DRAFT-1",
            entry_date=datetime.date(self.year, 1, 10),
            status=JournalEntry.Status.DRAFT,
            description="مسودة اختبار",
        )
        JournalLine.objects.create(entry=draft, account=get_account(self.company, "1100"), debit=Decimal("9999"))
        JournalLine.objects.create(entry=draft, account=get_account(self.company, "4000"), credit=Decimal("9999"))
        result = income_statement(self.company, self.jan_from, self.jan_to)
        self.assertEqual(Decimal(result["revenue"]), Decimal("1000.00"))
        ratios = financial_ratios(self.company, self.jan_from, self.jan_to, self.prior_year)
        self.assertEqual(Decimal(ratios["components"]["receivables"]), Decimal("1000.00"))

    def test_reversal_nets_to_zero_in_statements(self):
        # بيع آجل في يناير + تكلفة + تحصيل نقدي، ثم عكس الثلاثة:
        # الأصل يبقى في فترته والعكس يقع في يوم العكس (سياسة ١٥ ديسمبر)،
        # فقائمة يناير تُظهر البيع والتكلفة كما وقعا، وقائمة المدى كله
        # صفر لأن العكس ألغاهما في فترته.
        e1 = self._post(datetime.date(self.year, 1, 10), [("1100", "1000", 0), ("4000", 0, "1000")])
        e2 = self._post(datetime.date(self.year, 1, 10), [("5000", "400", 0), ("1200", 0, "400")])
        e3 = self._post(datetime.date(self.year, 1, 12), [("1000", "700", 0), ("1100", 0, "700")])
        reverse_journal(e1, created_by=self.user)
        reverse_journal(e2, created_by=self.user)
        reverse_journal(e3, created_by=self.user)
        jan_only = income_statement(self.company, self.jan_from, self.jan_to)
        self.assertEqual(jan_only["revenue"], "1000.00")
        self.assertEqual(jan_only["cogs"], "400.00")
        self.assertEqual(jan_only["net_income"], "600.00")
        today = LATE_MARCH
        full = income_statement(self.company, self.jan_from, today)
        self.assertEqual(full["revenue"], "0.00")
        self.assertEqual(full["cogs"], "0.00")
        self.assertEqual(full["net_income"], "0.00")
        sheet = balance_sheet(self.company, today)
        self.assertTrue(sheet["balanced"])
        self.assertEqual(sheet["assets"], "0.00")
        self.assertEqual(sheet["difference"], "0.00")
        flow = cash_flow(self.company, self.jan_from, today)
        self.assertEqual(flow["net_cash_flow"], "0.00")
        self.assertEqual(flow["check_difference"], "0.00")

    def test_comparison_endpoints(self):
        self._sale(self.year, "1000", "400")
        base = {
            "company": self.company.pk,
            "date_from": str(self.jan_from),
            "date_to": str(self.jan_to),
            "as_of": str(self.jan_to),
        }
        resp = self.client.get("/api/reports/ratios/", base)
        self.assertEqual(resp.status_code, 200, resp.content)
        # ١٦ نسبة بعد إضافة معدلات الدوران الثلاثة (انظر التست أعلاه).
        self.assertEqual(len(resp.data["ratios"]), 16)
        # القيود بلا فرع (على مستوى الشركة) — تُطلب المقارنة صراحة
        # بكل الفروع، فبلا ترويسة يكون النطاق فرع المستخدم.
        resp = self.client.get(
            "/api/reports/income-statement/",
            {**base, "compare_year": str(self.prior_year)},
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("comparison", resp.data)
        self.assertEqual(resp.data["comparison"]["revenue"]["current"], "1000.00")
        resp = self.client.get("/api/reports/cash-flow/", base)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("operating", resp.data)
        resp = self.client.get("/api/reports/trial-balance/", base)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("rows", resp.data)
        # سنة مقارنة غير صالحة → 400.
        resp = self.client.get("/api/reports/income-statement/", {**base, "compare_year": "abc"})
        self.assertEqual(resp.status_code, 400)
