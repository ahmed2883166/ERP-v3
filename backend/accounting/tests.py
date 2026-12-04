"""اختبارات المحاسبة: التوازن، العكس، الفترة المقفلة، ميزان المراجعة."""
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import (
    get_account, post_journal, reverse_journal, seed_default_chart,
    trial_balance,
)
from core.models import Period, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name="شركة الاختبار")
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234",
        role=User.Role.ADMIN, company=company, branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, user


class JournalTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")

    def _journal_body(self, debit=100, credit=100):
        return {
            "company": self.company.pk,
            "entry_date": str(self.today),
            "description": "قيد اختبار",
            "lines": [
                {"account": self.cash.pk, "debit": str(debit), "credit": "0"},
                {"account": self.revenue.pk, "debit": "0", "credit": str(credit)},
            ],
        }

    def test_unbalanced_journal_rejected(self):
        resp = self.client.post("/api/accounting/journals/", self._journal_body(100, 90), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_balanced_journal_posts(self):
        resp = self.client.post("/api/accounting/journals/", self._journal_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(resp.data["number"], "JE-00001")

    def test_reverse_journal(self):
        entry = post_journal(
            company=self.company, entry_date=self.today, description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(resp.data["reversal_of"], entry.pk)

    def test_reverse_twice_rejected(self):
        entry = post_journal(
            company=self.company, entry_date=self.today, description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("10"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("10")},
            ],
        )
        self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_closed_period_rejected(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.today, end_date__gte=self.today,
        ).update(is_closed=True)
        resp = self.client.post("/api/accounting/journals/", self._journal_body(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_trial_balance(self):
        post_journal(
            company=self.company, entry_date=self.today, description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
        )
        resp = self.client.get("/api/accounting/trial-balance/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {r["code"]: r for r in resp.data["rows"]}
        self.assertEqual(Decimal(rows["1000"]["debit"]), Decimal("1000"))
        self.assertEqual(Decimal(rows["4000"]["credit"]), Decimal("1000"))
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("1000"))
        self.assertEqual(Decimal(resp.data["totals"]["credit"]), Decimal("1000"))

    def test_reversed_journal_nets_to_zero_in_trial_balance(self):
        # مصروف 2000 ثم عكسه: المحصلة صفر لا −2000.
        expense = get_account(self.company, "6000")
        entry = post_journal(
            company=self.company, entry_date=self.today, description="مصروف",
            lines=[
                {"account": expense, "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
        )
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["6000"]["balance"], Decimal("2000"))
        resp = self.client.post(
            f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        result = trial_balance(self.company)
        rows = {r["code"]: r for r in result["rows"]}
        self.assertEqual(rows["6000"]["balance"], Decimal("0"))
        self.assertEqual(rows["1000"]["balance"], Decimal("0"))
        self.assertEqual(result["totals"]["debit"], result["totals"]["credit"])
        # سجل التدقيق محفوظ: القيدان موجودان ومربوطان.
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        reversal = JournalEntry.objects.get(reversal_of=entry)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company).count(), 2)

    def test_reversal_of_reversal_restores(self):
        entry = post_journal(
            company=self.company, entry_date=self.today, description="إيراد",
            lines=[
                {"account": self.cash, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        self.client.post(
            f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["4000"]["balance"], Decimal("0"))
        # عكس قيد العكس نفسه يعيد الأثر الأصلي.
        reversal = JournalEntry.objects.get(reversal_of=entry)
        resp = self.client.post(
            f"/api/accounting/journals/{reversal.pk}/reverse/", {},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["1000"]["balance"], Decimal("500"))
        self.assertEqual(rows["4000"]["balance"], Decimal("-500"))

    def test_reversal_in_closed_period_refused(self):
        entry = post_journal(
            company=self.company, entry_date=self.today, description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
        )
        create_fiscal_year(self.company, self.today.year)
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.today, end_date__gte=self.today,
        ).update(is_closed=True)
        resp = self.client.post(
            f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)


class OpeningEntryTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()

    def _post(self, lines):
        return self.client.post("/api/accounting/opening-entry/", {
            "entry_date": str(self.today), "lines": lines,
        }, format="json")

    def test_status_reports_covered_openings(self):
        resp = self.client.get("/api/accounting/opening-entry/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["already_posted"])
        self.assertIn("1100", resp.data["excluded_codes"])
        self.assertIn("1000", resp.data["excluded_codes"])

    def test_balanced_opening_posts_against_3100(self):
        resp = self._post([
            {"account": "1200", "debit": "5000", "credit": "0"},
            {"account": "3100", "debit": "0", "credit": "5000"},
        ])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["source_type"], "opening_entry")
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["1200"]["balance"], Decimal("5000"))
        self.assertEqual(rows["3100"]["balance"], Decimal("-5000"))

    def test_unbalanced_opening_refused(self):
        resp = self._post([
            {"account": "1200", "debit": "5000", "credit": "0"},
            {"account": "3100", "debit": "0", "credit": "4000"},
        ])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(JournalEntry.objects.filter(
            source_type="opening_entry").count(), 0)

    def test_opening_without_3100_refused(self):
        resp = self._post([
            {"account": "1200", "debit": "5000", "credit": "0"},
            {"account": "4000", "debit": "0", "credit": "5000"},
        ])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_excluded_account_refused(self):
        resp = self._post([
            {"account": "1100", "debit": "5000", "credit": "0"},
            {"account": "3100", "debit": "0", "credit": "5000"},
        ])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("1100", resp.data["detail"])

    def test_second_opening_refused(self):
        resp = self._post([
            {"account": "1200", "debit": "5000", "credit": "0"},
            {"account": "3100", "debit": "0", "credit": "5000"},
        ])
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post([
            {"account": "1200", "debit": "100", "credit": "0"},
            {"account": "3100", "debit": "0", "credit": "100"},
        ])
        self.assertEqual(resp.status_code, 400, resp.content)
