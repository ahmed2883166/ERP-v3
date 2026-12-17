"""فصل الخصم غير المتداول بحقل تصنيف الحساب لا باسمه (بند ١/١٨).

التصنيف كان بالاسم: أي حساب خصم في اسمه «قرض» يُعدّ غير متداول. فحساب
«قرض قصير الأجل» كان يخرج من الخصوم المتداولة بلا حق، وقرض طويل الأجل
باسم آخر («التزام إيجار طويل الأجل») كان يخفض النسبة الجارية كأنه مستحق
خلال سنة. الآن يُقرأ التصنيف من `ChartOfAccount.term` ويورث من الأب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, resolve_account_terms
from currency.tests import make_company
from reports.services import cash_flow, financial_ratios


class LiabilityTermClassificationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.date_from = datetime.date(2026, 1, 1)
        self.date_to = datetime.date(2026, 1, 31)
        self.loan_parent = ChartOfAccount.objects.create(
            company=self.company,
            code="2500",
            name_ar="التزامات طويلة الأجل",
            kind=ChartOfAccount.Kind.LIABILITY,
            term=ChartOfAccount.Term.NON_CURRENT,
        )
        # ابن بلا تصنيف: يورث «غير متداول» من أبيه.
        ChartOfAccount.objects.create(
            company=self.company,
            code="2501",
            name_ar="التزام إيجار تمويلي",
            kind=ChartOfAccount.Kind.LIABILITY,
            parent=self.loan_parent,
        )
        # «قرض» في الاسم وحده لم يعد يحكم: قرض قصير الأجل يبقى متداولًا.
        ChartOfAccount.objects.create(
            company=self.company,
            code="2410",
            name_ar="قرض قصير الأجل",
            kind=ChartOfAccount.Kind.LIABILITY,
            term=ChartOfAccount.Term.CURRENT,
        )

    def _post(self, lines, day=datetime.date(2026, 1, 15)):
        post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار تصنيف الخصوم",
            lines=[{"account": code, "debit": debit, "credit": credit} for code, debit, credit in lines],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_term_is_inherited_from_the_parent_account(self):
        terms = resolve_account_terms(self.company)
        self.assertEqual(terms["2500"], "non_current")
        self.assertEqual(terms["2501"], "non_current")
        self.assertEqual(terms["2410"], "current")
        # حساب بلا تصنيف في سلسلته متداول.
        self.assertEqual(terms["2000"], "current")

    def test_ratios_split_current_from_non_current_by_term(self):
        self._post([("1100", "100000", 0), ("4000", 0, "100000")])
        self._post([("1200", "40000", 0), ("2000", 0, "40000")])
        # قرض قصير الأجل 10,000: يبقى في المتداول رغم اسمه.
        self._post([("1000", "10000", 0), ("2410", 0, "10000")])
        # التزام إيجار تمويلي 30,000 على الابن 2501: غير متداول بالوراثة.
        self._post([("1000", "30000", 0), ("2501", 0, "30000")])

        result = financial_ratios(self.company, self.date_from, self.date_to, 2025)
        components = result["components"]

        self.assertEqual(Decimal(components["current_liabilities"]), Decimal("50000.00"))
        self.assertEqual(Decimal(components["non_current_liabilities"]), Decimal("30000.00"))
        self.assertEqual(Decimal(components["total_liabilities"]), Decimal("80000.00"))

    def test_non_current_liability_is_a_financing_flow_even_off_the_fixed_codes(self):
        """تصنيف التدفقات يقرأ التصنيف الزمني لا الاسم ولا كود 2400/2500 وحده."""
        ChartOfAccount.objects.create(
            company=self.company,
            code="2600",
            name_ar="التزامات إيجار طويل الأجل",
            kind=ChartOfAccount.Kind.LIABILITY,
            term=ChartOfAccount.Term.NON_CURRENT,
        )
        self._post([("1000", "50000", 0), ("2600", 0, "50000")], day=datetime.date(2026, 1, 10))
        self._post([("2600", "10000", 0), ("1000", 0, "10000")], day=datetime.date(2026, 1, 20))

        flow = cash_flow(self.company, self.date_from, self.date_to)

        self.assertEqual(flow["financing"]["inflows"], "50000.00")
        self.assertEqual(flow["financing"]["outflows"], "10000.00")
