"""مصروف الفائدة في تغطية الفائدة: ربط صريح، ومطابقة اسم على العربي والإنجليزي.

العيب (٢٠ ديسمبر ٢٠٢٦): الحسابات كانت تُطابق بالاسم العربي وحده وبحساسية
لحالة الحرف، فحساب «Interest Expense» الإنجليزي و«تكلفة التمويل» العربي
يسقطان من المقام. والأخطر: لو فيه أكتر من حساب فائدة وواحد بس اتطابق،
المقام يبقى ناقص وتطلع التغطية أكبر من الحقيقة بلا أي تحذير.

القاعدة الآن:
- مفتاح `interest_expense_accounts` في ربط الحسابات المحاسبية هو المصدر
  الوحيد حين يُضبط (أكثر من حساب مسموح، وكلها تُجمع في المقام).
- بلا ربط: مطابقة الاسم على `name_ar` و`name_en` معًا، بحروف صغيرة،
  بكلمات فائدة/فوائد/تمويل/interest/finance cost، واستبعاد الدخل
  والاستثمار والعائد.
- بلا مطابقة: النسبة None برسالة تعدّد حسابات المصروف الموجودة، ولا
  تُضم «مصروفات بنكية وعمولات» 6010 تلقائيًا — العمولات ليست فائدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.serializers import AccountingSettingsSerializer
from accounting.services import accounting_settings, post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import financial_ratios

D = Decimal


class InterestExpenseBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.date_from = datetime.date(2026, 1, 1)
        self.date_to = datetime.date(2026, 12, 31)

    def account(self, code, name_ar, name_en="", kind=ChartOfAccount.Kind.EXPENSE, parent=None):
        return ChartOfAccount.objects.create(
            company=self.company,
            code=code,
            name_ar=name_ar,
            name_en=name_en,
            kind=kind,
            parent=parent,
        )

    def post_revenue_and_interest(self, revenue, interest_lines):
        """إيراد نقدي مقابل مصروف الفائدة (سطور: [(حساب، مبلغ)]) — بلا خزينة."""
        lines = [
            {"account": "1100", "debit": D(revenue), "credit": D("0")},
            {"account": "4300", "debit": D("0"), "credit": D(revenue)},
        ]
        for account, amount in interest_lines:
            lines.append({"account": account, "debit": D(amount), "credit": D("0")})
            lines.append({"account": "2000", "debit": D("0"), "credit": D(amount)})
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 30),
            description="إيراد ومصروف فائدة",
            lines=lines,
            branch=self.branch,
        )

    def report(self):
        return financial_ratios(self.company, self.date_from, self.date_to, compare_year=2025)

    def coverage(self, report=None):
        report = report or self.report()
        return next(row for row in report["ratios"] if row["key"] == "interest_coverage")

    def interest_total(self, report=None):
        report = report or self.report()
        return sum((D(row["amount"]) for row in report["interest_expense_accounts"]), D("0"))


class NameFallbackTests(InterestExpenseBase):
    def test_english_name_only_is_matched(self):
        account = self.account("6091", "مصروفات متنوعة", name_en="Interest Expense")
        self.post_revenue_and_interest("120000", [(account, "5000")])
        report = self.report()
        # 120,000 ÷ 5,000 — الحساب الإنجليزي وحده كان لا يُطابق فيسقط المقام.
        self.assertEqual(self.coverage(report)["value"], "24.0000")
        self.assertEqual(report["interest_expense_source"], "name")
        self.assertEqual([row["code"] for row in report["interest_expense_accounts"]], ["6091"])

    def test_arabic_financing_cost_is_matched(self):
        account = self.account("6092", "تكلفة التمويل")
        self.post_revenue_and_interest("120000", [(account, "6000")])
        report = self.report()
        self.assertEqual(self.coverage(report)["value"], "20.0000")
        self.assertEqual(report["interest_expense_source"], "name")

    def test_mixed_case_english_is_matched(self):
        account = self.account("6093", "مصروفات أخرى", name_en="INTEREST Expense")
        self.post_revenue_and_interest("120000", [(account, "4000")])
        report = self.report()
        self.assertEqual(self.coverage(report)["value"], "30.0000")

    def test_two_matching_accounts_are_both_in_the_denominator(self):
        first = self.account("6094", "فوائد قروض")
        second = self.account("6095", "أعباء تمويل")
        self.post_revenue_and_interest("120000", [(first, "5000"), (second, "3000")])
        report = self.report()
        # المقام 8,000 لا 5,000: (112,000 + 8,000) ÷ 8,000 = 15.
        self.assertEqual(self.interest_total(report), D("8000.00"))
        self.assertEqual(self.coverage(report)["value"], "15.0000")
        self.assertEqual(
            [row["code"] for row in report["interest_expense_accounts"]],
            ["6094", "6095"],
        )
        # التباس المطابقة يُعلن: أكثر من حساب مطابق يُعدَّد في الرسالة.
        self.assertIn("6094", report["interest_expense_note_ar"])
        self.assertIn("6095", report["interest_expense_note_ar"])
        self.assertIn("مجموع 2 حسابات", report["interest_expense_note_ar"])


class ExplicitMappingTests(InterestExpenseBase):
    def test_mapping_is_the_only_source(self):
        bank_charges = ChartOfAccount.objects.get(company=self.company, code="6010")
        by_name = self.account("6096", "فوائد قروض")
        self.post_revenue_and_interest("120000", [(bank_charges, "2000"), (by_name, "7000")])
        settings_row = accounting_settings(self.company)
        settings_row.interest_expense_accounts.set([bank_charges])
        report = self.report()
        # الربط صريح: 2,000 فقط في المقام، وحساب المطابقة بالاسم خارج الحساب.
        self.assertEqual(self.interest_total(report), D("2000.00"))
        self.assertEqual(report["interest_expense_source"], "mapping")
        self.assertEqual([line["code"] for line in report["interest_expense_accounts"]], ["6010"])
        # (111,000 + 2,000) ÷ 2,000 = 56.5 — صافي الربح يحمل الفائدة السبعة آلاف
        # غير المربوطة، وEBIT = صافي الربح + مصروف الفائدة المربوط فقط.
        self.assertEqual(self.coverage(report)["value"], "56.5000")
        self.assertIn("الربط الصريح", report["interest_expense_note_ar"])

    def test_mapping_accepts_more_than_one_expense_account(self):
        first = self.account("6097", "مصروف تمويل أول")
        second = self.account("6098", "مصروف تمويل ثانٍ")
        self.post_revenue_and_interest("120000", [(first, "3000"), (second, "1000")])
        settings_row = accounting_settings(self.company)
        settings_row.interest_expense_accounts.set([first, second])
        report = self.report()
        self.assertEqual(self.interest_total(report), D("4000.00"))
        self.assertEqual(self.coverage(report)["value"], "30.0000")

    def test_mapping_refuses_a_non_expense_account(self):
        revenue = ChartOfAccount.objects.get(company=self.company, code="4300")
        row = accounting_settings(self.company)
        serializer = AccountingSettingsSerializer(row, data={"interest_expense_accounts": [revenue.pk]}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("interest_expense_accounts", serializer.errors)

    def test_mapping_saves_and_is_read_back(self):
        account = self.account("6099", "مصروفات بنكية وعمولات أخرى")
        row = accounting_settings(self.company)
        serializer = AccountingSettingsSerializer(row, data={"interest_expense_accounts": [account.pk]}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.assertEqual(
            list(accounting_settings(self.company).interest_expense_accounts.values_list("code", flat=True)),
            ["6099"],
        )

    def test_mapped_parent_aggregates_its_children(self):
        parent = self.account("6090", "مصروفات تمويلية")
        child = self.account("6091", "عمولات", parent=parent)
        self.post_revenue_and_interest("120000", [(child, "4000")])
        settings_row = accounting_settings(self.company)
        settings_row.interest_expense_accounts.set([parent])
        report = self.report()
        # الربط على الأب وحده: حركة الابن (اسمه «عمولات» بلا كلمة فائدة)
        # تدخل المقام لأن الأب يمثل شجرته — وإلا نقص المقام وكبرت التغطية.
        self.assertEqual(self.interest_total(report), D("4000.00"))
        self.assertEqual(self.coverage(report)["value"], "30.0000")
        row = report["interest_expense_accounts"][0]
        self.assertEqual(row["code"], "6090")
        self.assertTrue(row.get("includes_children"))
        self.assertEqual(row.get("aggregated_accounts"), 1)


class NoMatchTests(InterestExpenseBase):
    def test_bank_charges_alone_are_not_interest(self):
        bank_charges = ChartOfAccount.objects.get(company=self.company, code="6010")
        self.post_revenue_and_interest("120000", [(bank_charges, "1500")])
        report = self.report()
        coverage = self.coverage(report)
        # العمولات ليست فائدة: النسبة None لا 81.
        self.assertIsNone(coverage["value"])
        self.assertIsNone(report["interest_expense_source"])
        self.assertEqual(report["interest_expense_accounts"], [])
        self.assertIn("6010", coverage["note_ar"])
        self.assertIn("اربط حسابات مصروف الفائدة", coverage["note_ar"])

    def test_no_expense_account_at_all_keeps_the_short_message(self):
        # إعدادات المحاسبة تربط حساب مصروف مخصص الإجازات (6215) بـPROTECT، فحذف
        # كل حسابات المصروف كان يرمي ProtectedError قبل أن يصل الاختبار لحارسه.
        # الحارس هنا «لا مصروف فائدة معروف»، والفك قبل الحذف ينشئ نفس الحالة:
        # شركة بلا أي حساب مصروف.
        # الروابط الافتراضية الجديدة (فروق العملة المحققة والدخل البنكي) تُضاف
        # إلى نفس الحالة: شركة بلا أي حساب مصروف ولا ربط يقف في طريق الحذف.
        AccountingSettings.objects.filter(company=self.company).update(
            leave_provision_expense_account=None,
            realized_fx_loss_account=None,
            realized_fx_gain_account=None,
            unrealized_fx_loss_account=None,
            unrealized_fx_gain_account=None,
            bank_income_account=None,
        )
        ChartOfAccount.objects.filter(company=self.company, kind=ChartOfAccount.Kind.EXPENSE).delete()
        report = self.report()
        self.assertIsNone(self.coverage(report)["value"])
        self.assertEqual(self.coverage(report)["note_ar"], "لا تُحسب: لا مصروف فائدة معروف.")
        self.assertEqual(report["interest_expense_unmatched_accounts"], [])

    def test_matched_account_without_movement_says_so(self):
        self.account("6090", "فوائد بنكية")
        report = self.report()
        self.assertIsNone(self.coverage(report)["value"])
        self.assertEqual(self.coverage(report)["note_ar"], "لا تُحسب: لا حركة على حسابات مصروف الفائدة في الفترة.")

    def test_name_matched_child_under_unmapped_parent_is_matched_alone(self):
        parent = self.account("6092", "مصروفات متنوعة")
        child = self.account("6093", "فوائد بنكية", parent=parent)
        self.post_revenue_and_interest("120000", [(child, "5000")])
        report = self.report()
        # مسار الاسم على الحساب نفسه: الابن يتطابق وحده، والأب بلا كلمة فائدة
        # لا يدخل — ولا تُجمع شجرة الأب في مسار الاسم.
        self.assertEqual([row["code"] for row in report["interest_expense_accounts"]], ["6093"])
        self.assertEqual(report["interest_expense_source"], "name")
        self.assertEqual(self.coverage(report)["value"], "24.0000")
