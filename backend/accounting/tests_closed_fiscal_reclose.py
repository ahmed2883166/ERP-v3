"""سنة/فترة مقفلة لا تُعدَّل، وإعادة فتح فترة واحدة ثم إعادة الإقفال."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.services import post_journal
from accounting.tests import make_company
from core.services import create_fiscal_year


class ClosedFiscalEditTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy24 = create_fiscal_year(self.company, 2024)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 15),
            description="إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
        )
        close_fiscal_year(self.company, self.fy24, user=self.user)
        self.fy24.refresh_from_db()

    def test_closed_fiscal_year_name_and_boundaries_refused_via_api(self):
        url = f"/api/core/fiscal-years/{self.fy24.pk}/?company={self.company.pk}"
        for payload in (
            {"name": "2024 معدلة"},
            {"end_date": "2026-06-30"},
            {"start_date": "2023-12-01"},
        ):
            resp = self.client.patch(url, payload, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
        self.fy24.refresh_from_db()
        self.assertEqual(self.fy24.name, "2024")
        self.assertEqual(self.fy24.start_date, datetime.date(2024, 1, 1))
        self.assertEqual(self.fy24.end_date, datetime.date(2024, 12, 31))

    def test_closed_period_dates_refused_via_api_and_model(self):
        december = self.fy24.periods.get(start_date=datetime.date(2024, 12, 1))
        resp = self.client.patch(
            f"/api/core/periods/{december.pk}/?company={self.company.pk}",
            {"end_date": "2026-06-30"},
            format="json",
        )
        # الفترة للقراءة فقط عبر API أصلًا.
        self.assertEqual(resp.status_code, 405, resp.content)
        december.end_date = datetime.date(2026, 6, 30)
        with self.assertRaises(ValidationError):
            december.full_clean()
        december.refresh_from_db()
        self.assertEqual(december.end_date, datetime.date(2024, 12, 31))

    def test_open_fiscal_year_still_editable(self):
        fy25 = create_fiscal_year(self.company, 2025)
        resp = self.client.patch(
            f"/api/core/fiscal-years/{fy25.pk}/?company={self.company.pk}",
            {"name": "2025م"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_reopen_june_only_then_reclose(self):
        june = self.fy24.periods.get(start_date=datetime.date(2024, 6, 1))
        reopen_fiscal_year(self.company, self.fy24, user=self.user, period=june)
        states = {p.start_date.month: p for p in self.fy24.periods.all()}
        self.assertFalse(states[6].is_closed)
        self.assertTrue(states[12].is_closed)
        # علامة ديسمبر محفوظة رغم فتحها المؤقت لعكس قيد الإقفال.
        self.assertTrue(states[12].closed_by_year_close)
        self.assertEqual(sum(p.is_closed for p in states.values()), 11)

        # تصحيح داخل يونيو المفتوحة، ثم إعادة الإقفال: قيد الإقفال
        # مؤرخ 31 ديسمبر وفترة ديسمبر مغلقة — يجب أن ينجح.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 20),
            description="تصحيح إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("200")},
                {"account": "4000", "credit": Decimal("200")},
            ],
        )
        self.fy24.refresh_from_db()
        fy, entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.entry_date, datetime.date(2024, 12, 31))
        self.assertTrue(all(p.is_closed for p in fy.periods.all()))

        # إعادة فتح كاملة بعدها تستعيد كل الفترات (العلامات محفوظة).
        reopen_fiscal_year(self.company, fy, user=self.user)
        self.assertTrue(all(not p.is_closed for p in fy.periods.all()))


class BranchClosingAttributionTests(TestCase):
    def test_closing_lines_attributed_per_branch(self):
        from accounting.services import trial_balance
        from core.models import Branch
        from reports.services import balance_sheet, income_statement

        company, user = make_company()
        branch_a = company.branches.filter(is_main=True).first()
        branch_b = Branch.objects.create(company=company, name="فرع B")
        fy = create_fiscal_year(company, 2024)
        for branch, amount in ((branch_a, "100000"), (branch_b, "50000")):
            post_journal(
                company=company,
                entry_date=datetime.date(2024, 6, 15),
                description="إيراد فرع",
                branch=branch,
                lines=[
                    {"account": "1000", "debit": Decimal(amount)},
                    {"account": "4000", "credit": Decimal(amount)},
                ],
            )
        _fy, entry = close_fiscal_year(company, fy, user=user)
        # سطور الإقفال والأرباح المرحلة منسوبة لفرعها.
        retained = {line.branch_id: line.credit for line in entry.lines.all() if line.account.code == "3200"}
        self.assertEqual(retained, {branch_a.pk: Decimal("100000"), branch_b.pk: Decimal("50000")})

        def tb(branch=None):
            data = trial_balance(
                company,
                date_from=datetime.date(2024, 1, 1),
                date_to=datetime.date(2024, 12, 31),
                branch=branch,
            )
            return {r["code"]: Decimal(r["balance"]) for r in data["rows"]}

        # ميزان كل فرع: P&L مصفَّر والأرباح المرحلة بقدر ربحه؛
        # والشركة مجموع الفرعين.
        self.assertEqual(tb(branch_a).get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb(branch_a)["3200"], Decimal("-100000"))
        self.assertEqual(tb(branch_b).get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb(branch_b)["3200"], Decimal("-50000"))
        self.assertEqual(tb().get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb()["3200"], Decimal("-150000"))

        # قائمة الدخل تستبعد الإقفال: ربح الفترة ثابت لكل فرع.
        for branch, profit in ((branch_a, "100000.00"), (branch_b, "50000.00"), (None, "150000.00")):
            stmt = income_statement(company, datetime.date(2024, 1, 1), datetime.date(2024, 12, 31), branch=branch)
            self.assertEqual(stmt["net_income"], profit)
        # ميزانية كل فرع متوازنة والأرباح المرحلة داخل حقوق الملكية.
        for branch, equity in ((branch_a, "100000.00"), (branch_b, "50000.00"), (None, "150000.00")):
            sheet = balance_sheet(company, datetime.date(2024, 12, 31), branch=branch)
            self.assertTrue(sheet["balanced"], sheet)
            self.assertEqual(sheet["equity"], equity)
            self.assertEqual(sheet["net_income"], "0.00")


class ManualEndPeriodClosingTests(TestCase):
    def test_close_year_when_final_period_was_closed_manually(self):
        company, user = make_company()
        year = create_fiscal_year(company, 2024)
        cycle_end = year.end_date
        closing_month = year.periods.get(end_date=cycle_end)
        lines = [
            {"account": "1000", "debit": Decimal("1000")},
            {"account": "4000", "credit": Decimal("1000")},
        ]
        post_journal(company=company, entry_date=datetime.date(2024, 6, 15), description="إيراد", lines=lines)
        closing_month.is_closed = True
        closing_month.save(update_fields=["is_closed"])
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            post_journal(company=company, entry_date=cycle_end, description="قيد يدوي", lines=lines)
        year, entry = close_fiscal_year(company, year, user=user)
        self.assertTrue(year.is_closed)
        self.assertEqual(entry.entry_date, cycle_end)
        self.assertEqual(entry.source_type, "closing")
        closing_month.refresh_from_db()
        self.assertTrue(closing_month.is_closed)
        self.assertFalse(closing_month.closed_by_year_close)
        reopen_fiscal_year(company, year, user=user)
        closing_month.refresh_from_db()
        self.assertTrue(closing_month.is_closed)
        self.assertFalse(closing_month.closed_by_year_close)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            post_journal(company=company, entry_date=cycle_end, description="قيد يدوي", lines=lines)
