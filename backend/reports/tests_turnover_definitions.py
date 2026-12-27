"""تعريفات أيام الدوران: ذمم تجارية ومشتريات، لا كل الإيراد وتكلفة المبيعات.

عيب ٢٠ ديسمبر ٢٠٢٦ (تقرير القوائم والنسب):
- أيام التحصيل بسطها 1100/1120 فقط، فذمم غير مفوترة (1230) ومحجوز ضمان
  مستخلصات (1310) كانت خارج البسط، والذمم تبدو أصغر مما هي.
- أيام السداد بسطها شجرة 2000 وحدها، فالتزام شراء أصل رأسمالي كان يُحسب
  موردًا (220 يومًا في الشركة المفحوصة)، ومقامها تكلفة المبيعات لا
  المشتريات، فتُهمل حركة المخزون داخل الفترة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import financial_ratios
from retail.tests import make_company


class TurnoverDefinitionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        # التزام شراء أصل ثابت: حساب فرعي تحت الموردين — ليس موردًا.
        payable_root = ChartOfAccount.objects.get(company=self.company, code="2000")
        ChartOfAccount.objects.filter(company=self.company, code="2009").delete()
        ChartOfAccount.objects.create(
            company=self.company,
            code="2009",
            name_ar="التزام شراء أصل ثابت",
            kind="liability",
            parent=payable_root,
        )
        # 2020 (GRNI) و1230/1140 تُنشأ عند الحاجة لا في الدليل الافتراضي.
        for code, name, kind in (
            ("2020", "بضاعة مستلمة لم تُفوتر", "liability"),
            ("1230", "ذمم غير مفوترة — بوالص مسلمة", "asset"),
            ("1140", "ضريبة خصم منبع مدينة", "asset"),
        ):
            ChartOfAccount.objects.get_or_create(
                company=self.company, code=code, defaults={"name_ar": name, "kind": kind}
            )
        # الافتتاحي: ذمم تجارية + ضريبة خصم منبع + مخزون + موردون + GRNI.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_from,
            description="افتتاحي",
            lines=[
                {"account": "1100", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "1230", "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": "1140", "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "2000", "debit": Decimal("0"), "credit": Decimal("8000")},
                {"account": "2020", "debit": Decimal("0"), "credit": Decimal("3000")},
                {"account": "2009", "debit": Decimal("0"), "credit": Decimal("6000")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            source_type="opening_entry",
            source_id="TD-OPEN",
            # 2000 صار له ابن (2009) في هذا الـfixture: الافتتاحي يحاكي قيدًا
            # سابقًا على الجذر، والمنع الجديد في post_journal لا يمسّ قيدًا قديمًا.
            allow_parent_account=True,
        )
        # مشتريات 20,000 على الموردين، بيع آجل 50,000، وتكلفة مبيعات 30,000.
        day = self.date_from + datetime.timedelta(days=30)
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="مشتريات",
            lines=[
                {"account": "1200", "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": "2000", "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            source_type="purchase",
            source_id="TD-PUR",
            allow_parent_account=True,
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="بيع آجل",
            lines=[
                {"account": "1100", "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            source_type="sale",
            source_id="TD-SALE",
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="تكلفة المبيعات",
            lines=[
                {"account": "5000", "debit": Decimal("30000"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal("30000")},
            ],
            source_type="cogs",
            source_id="TD-COGS",
        )

    def _report(self):
        return financial_ratios(self.company, self.date_from, self.date_to, self.date_from.year - 1)

    def test_receivables_are_trade_only(self):
        """الذمم التجارية = 1100 + 1230 (+1120/1310) بلا 1140 ضريبة خصم منبع."""
        report = self._report()
        self.assertEqual(Decimal(report["components"]["receivables"]), Decimal("65000.00"))
        averaged = report["averaging"]["components"]["receivables"]
        self.assertEqual(Decimal(averaged["opening"]), Decimal("15000.00"))
        self.assertEqual(Decimal(averaged["average"]), Decimal("40000.00"))

    def test_payables_exclude_non_trade_asset_purchase(self):
        """التزام شراء أصل 6,000 لا يُحسب ضمن الموردين التجاريين."""
        report = self._report()
        self.assertEqual(Decimal(report["components"]["payables"]), Decimal("31000.00"))
        averaged = report["averaging"]["components"]["payables"]
        self.assertEqual(Decimal(averaged["opening"]), Decimal("11000.00"))
        self.assertEqual(Decimal(averaged["average"]), Decimal("21000.00"))

    def test_days_use_trade_balances_and_purchases(self):
        """أيام التحصيل على الذمم التجارية، وأيام السداد على المشتريات.

        الذمم التجارية 40,000 ÷ إيراد 50,000 · الموردون التجاريون 21,000 ÷
        مشتريات 20,000 (لا تكلفة مبيعات 30,000). أيام الفترة من التقرير
        نفسه (الفترة الافتراضية شهر)، فلا تُفترض ٣٦٥.
        """
        report = self._report()
        days = Decimal(report["days"])
        ratios = {row["key"]: row for row in report["ratios"]}
        expected_receivables = (Decimal("40000") / Decimal("50000") * days).quantize(Decimal("0.0001"))
        expected_payables = (Decimal("21000") / Decimal("20000") * days).quantize(Decimal("0.0001"))
        self.assertEqual(ratios["receivables_days"]["value"], str(expected_receivables))
        self.assertEqual(ratios["payables_days"]["value"], str(expected_payables))
        # التعريف القديم كان يعطي 35,000 ÷ 50,000 = 0.7 و 18,000 ÷ 30,000 = 0.6.
        self.assertNotEqual(
            ratios["receivables_days"]["value"], str((Decimal("0.7") * days).quantize(Decimal("0.0001")))
        )
        self.assertNotEqual(ratios["payables_days"]["value"], str((Decimal("0.6") * days).quantize(Decimal("0.0001"))))
