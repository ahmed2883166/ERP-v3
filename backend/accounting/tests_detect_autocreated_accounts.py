"""كشف الحسابات المزروعة بالكود الافتراضي — قراءة فقط، بلا إصلاح."""

import datetime
import io
import json

from django.core.management import call_command
from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import (
    accounting_settings,
    get_or_create_account,
    post_journal,
    reverse_journal,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name


class DetectAutocreatedAccountsTests(TestCase):
    def _run(self, company):
        out = io.StringIO()
        call_command("detect_autocreated_accounts", "--company", str(company.pk), "--json", stdout=out)
        return json.loads(out.getvalue())[0]

    def test_flags_standard_account_created_by_code_path_when_link_points_elsewhere(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        # شركة بدليل مختلف: 2140 غير موجود، ومسار قديم أنشأه في شجرتها.
        accounting_settings(company).__class__.objects.filter(company=company).update(accrued_expense_account=None)
        ChartOfAccount.objects.filter(company=company, code="2120").delete()
        planted = get_or_create_account(company, "2120")
        branch = company.branches.filter(is_main=True).first()
        entry = JournalEntry.objects.create(
            company=company, branch=branch, entry_date=datetime.date.today(), description="حركة قديمة"
        )
        JournalLine.objects.create(entry=entry, account=planted, debit=0, credit=500)
        # والربط الآن يشير إلى حساب آخر للدور نفسه.
        custom = ChartOfAccount.objects.create(
            company=company,
            code="9350",
            name_ar="مصروفات مستحقة (شجرة الشركة)",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        row = accounting_settings(company)
        row.accrued_expense_account = custom
        row.save(update_fields=["accrued_expense_account"])

        report = self._run(company)
        codes = {r["code"]: r for r in report["rows"]}
        self.assertIn("2120", codes)
        self.assertEqual(codes["2120"]["linked_code"], "9350")
        self.assertTrue(codes["2120"]["split"])
        self.assertEqual(codes["2120"]["lines"], 1)

    def test_clean_chart_reports_nothing(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        report = self._run(company)
        self.assertEqual(report["total"], 0)

    # --- قاعدة الحركة: القيود الفعّالة فقط، والرصيد بالطبيعة ---

    def _plant(self, company, code="2120"):
        """حساب قياسي زُرع في شجرة الشركة بعد حذفه منها (كما يفعل الكود القديم)."""
        ChartOfAccount.objects.filter(company=company, code=code).delete()
        return get_or_create_account(company, code)

    def _entry(self, company, account, debit="0", credit="0", status=JournalEntry.Status.POSTED):
        branch = company.branches.filter(is_main=True).first()
        entry = JournalEntry.objects.create(
            company=company,
            branch=branch,
            entry_date=datetime.date.today(),
            description="حركة اختبار",
            status=status,
        )
        JournalLine.objects.create(entry=entry, account=account, debit=debit, credit=credit)
        return entry

    def test_draft_entry_is_not_counted_as_movement(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        planted = self._plant(company)
        self._entry(company, planted, credit="500")
        self._entry(company, planted, credit="900", status=JournalEntry.Status.DRAFT)
        self._entry(company, planted, credit="700", status=JournalEntry.Status.CANCELLED)

        row = {r["code"]: r for r in self._run(company)["rows"]}["2120"]
        self.assertEqual(row["lines"], 1)
        self.assertEqual(row["credit"], "500.00")
        self.assertEqual(row["balance"], "500.00")

    def test_reversed_pair_nets_to_zero(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        planted = self._plant(company)
        original = post_journal(
            company=company,
            entry_date=datetime.date.today(),
            description="استحقاق",
            lines=[
                {"account": planted, "debit": "0", "credit": "500"},
                {"account": get_or_create_account(company, "5700"), "debit": "500", "credit": "0"},
            ],
        )
        reverse_journal(original, entry_date=datetime.date.today())

        row = {r["code"]: r for r in self._run(company)["rows"]}["2120"]
        # القيدان الفعّالان معًا (الأصل المعكوس + قيد العكس) يلغيان أثرهما.
        self.assertEqual(row["lines"], 2)
        self.assertEqual(row["balance"], "0.00")
        self.assertEqual(row["debit"], row["credit"])

    def test_liability_reads_on_the_credit_side(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        planted = self._plant(company)
        self._entry(company, planted, credit="500")
        expense = self._plant(company, "5700")
        self._entry(company, expense, debit="500")

        rows = {r["code"]: r for r in self._run(company)["rows"]}
        # خصم: دائن ٥٠٠ يعني رصيدًا موجبًا على جهته، لا −٥٠٠.
        self.assertEqual(rows["2120"]["balance"], "500.00")
        self.assertEqual(rows["2120"]["side"], "credit")
        self.assertEqual(rows["2120"]["side_label"], "دائن")
        # مصروف: مدين ٥٠٠ يبقى موجبًا على جهته.
        self.assertEqual(rows["5700"]["balance"], "500.00")
        self.assertEqual(rows["5700"]["side"], "debit")
