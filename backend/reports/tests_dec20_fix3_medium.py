"""دفعة 3 — بنود قوائم متوسطة: ق-5 تأكيد جماعي تقديري، ق-8 مجمل
نشاط، ق-10 مقارنة مقفلة، ج-1 تقسيم متداول 1900 في فرع مستقبِل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year
from accounting.services import get_account, get_or_create_account, post_journal
from accounting.tests import make_company
from core.test_support import drop_older_fiscal_years
from core.services import create_fiscal_year
from reports.services import balance_sheet, balance_sheet_comparison, financial_ratios, income_statement

D = Decimal


class Fix3StatementsMediumTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()

    def _post(self, lines, day=datetime.date(2026, 6, 15), branch=None):
        return post_journal(
            company=self.company,
            branch=branch or self.branch,
            entry_date=day,
            description="قيد اختبار دفعة 3",
            lines=lines,
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    # ق-8: هامش 0.4000 لا 0.4814 — مقاولات وعملة خارج مجمل التجاري،
    # وتكلفة المشروع تقابل إيرادها داخل المجمل.
    def test_gross_profit_is_activity_only(self):
        create_fiscal_year(self.company, 2026)
        # مبيعات 100,000 وتكلفتها 60,000 (هامش تجاري 40%).
        self._post(
            [
                {"account": "1100", "debit": D("100000")},
                {"account": "4000", "credit": D("100000")},
                {"account": "5000", "debit": D("60000")},
                {"account": "2000", "credit": D("60000")},
            ]
        )
        # مقاولات 50,000 وتكلفة مشروع 45,000 + ربح عملة 10,000.
        self._post(
            [
                {"account": "1100", "debit": D("60000")},
                {"account": "4300", "credit": D("50000")},
                {"account": "4710", "credit": D("10000")},
                {"account": "6300", "debit": D("45000")},
                {"account": "2000", "credit": D("45000")},
            ]
        )
        report = income_statement(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))
        self.assertEqual(report["activity_revenue"], "150000.00")
        self.assertEqual(report["other_revenue"], "10000.00")
        self.assertEqual(report["revenue"], "160000.00")
        # مجمل = 150,000 − 60,000 − 45,000 = 45,000 (لا 160,000 − 60,000).
        self.assertEqual(report["gross_profit"], "45000.00")
        self.assertEqual(report["net_income"], "55000.00")
        sections = {section["key"]: section for section in report["sections"]}
        self.assertEqual(sections["other_revenue"]["total"], "10000.00")
        self.assertEqual(
            [line["code"] for line in sections["other_revenue"]["lines"]],
            ["4710"],
        )
        ratios = financial_ratios(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), 2025)
        gross_margin = next(r for r in ratios["ratios"] if r["key"] == "gross_margin")
        # 45,000 ÷ 150,000 = 0.3 — مقامها إيراد النشاط لا كل الإيراد.
        self.assertEqual(D(gross_margin["value"]), D("0.3000"))

    # ق-10: سنتان مقفلتان تُقارنان بنتيجتهما لا بصفر مقابل صفر.
    def test_closed_years_comparison_shows_year_result(self):
        # سنتان منتهيتان فعلًا (لا سنة جارية تُرفض إقفالها المبكر).
        fy25 = create_fiscal_year(self.company, 2024)
        fy26 = create_fiscal_year(self.company, 2025)
        for year, profit in ((2024, "66000"), (2025, "68000")):
            self._post(
                [
                    {"account": "1000", "debit": D(profit)},
                    {"account": "4000", "credit": D(profit)},
                ],
                day=datetime.date(year, 6, 15),
            )
        drop_older_fiscal_years(self.company, fy25)
        close_fiscal_year(self.company, fy25)
        close_fiscal_year(self.company, fy26)
        cmp = balance_sheet_comparison(self.company, datetime.date(2025, 12, 31), 2024)
        self.assertEqual(cmp["comparison"]["net_income"]["current"], "0.00")
        self.assertEqual(cmp["comparison"]["net_income_closed"]["current"], "68000.00")
        self.assertEqual(cmp["comparison"]["net_income_closed"]["prior"], "66000.00")
        self.assertEqual(cmp["comparison"]["year_result"]["current"], "68000.00")
        self.assertEqual(cmp["comparison"]["year_result"]["prior"], "66000.00")
        self.assertEqual(cmp["comparison"]["year_result"]["variance"], "2000.00")

    # ج-1: مخزون 50,000 وجارٍ دائن 50,000 في فرع مستقبِل — التقسيم
    # المتداول والأقسام يوافقان الإجماليات (50,000/50,000 لا صفر/صفر).
    def test_branch_clearing_split_matches_totals(self):
        create_fiscal_year(self.company, 2026)
        branch_b = self.company.branches.create(name="فرع ب")
        inventory = get_account(self.company, "1200")
        clearing = get_or_create_account(self.company, "1900")
        for account in (inventory, clearing):
            account.statement_class = "CURRENT_ASSET"
            account.statement_class_estimated = False
            account.save(update_fields=["statement_class", "statement_class_estimated"])
        self._post(
            [
                {"account": "1200", "debit": D("50000")},
                {"account": "1900", "credit": D("50000")},
            ],
            branch=branch_b,
        )
        sheet = balance_sheet(self.company, datetime.date(2026, 12, 31), branch=branch_b)
        self.assertEqual(sheet["assets"], "50000.00")
        self.assertEqual(sheet["liabilities"], "50000.00")
        split = sheet["statement_split"]
        self.assertEqual(split["current_assets"], "50000.00")
        self.assertEqual(split["current_liabilities"], "50000.00")
        sections = {section["key"]: section for section in sheet["sections"]}
        self.assertEqual(sections["current_assets"]["total"], "50000.00")
        self.assertEqual(sections["current_liabilities"]["total"], "50000.00")
        self.assertIn("1900", [line["code"] for line in sections["current_liabilities"]["lines"]])

    # ق-5: 2400 «تمويل بنكي» يبقى متداولًا معلَّمًا حتى تأكيد جماعي
    # موجّه واحد يحرّكه لغير متداول ويمسح العلامة — لا حسابًا حسابًا.
    def test_bulk_confirm_estimated_classification(self):
        from rest_framework.test import APIClient

        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="2400").delete()
        account = ChartOfAccount.objects.create(
            company=self.company, code="2400", name_ar="تمويل بنكي", kind="liability"
        )
        self.assertEqual(account.statement_class, "CURRENT_LIABILITY")
        self.assertTrue(account.statement_class_estimated)
        self.assertEqual(account.suggested_statement_class(), "NON_CURRENT_LIABILITY")
        client = APIClient()
        client.force_authenticate(self.user)
        listed = client.get(f"/api/accounting/accounts/?company={self.company.pk}&estimated=1")
        self.assertEqual(listed.status_code, 200, listed.content[:300])
        row = next(r for r in listed.json() if r["id"] == account.pk)
        self.assertEqual(row["suggested_statement_class"], "NON_CURRENT_LIABILITY")
        res = client.post(
            f"/api/accounting/accounts/confirm-estimated/?company={self.company.pk}",
            {"items": [{"id": account.pk, "statement_class": "NON_CURRENT_LIABILITY"}]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content[:300])
        account.refresh_from_db()
        self.assertEqual(account.statement_class, "NON_CURRENT_LIABILITY")
        self.assertFalse(account.statement_class_estimated)
