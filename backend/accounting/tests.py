"""اختبارات المحاسبة: التوازن، العكس، الفترة المقفلة، ميزان المراجعة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountPeriodBalance, JournalEntry
from accounting.services import (
    NegativeTreasuryConfirmationRequired,
    _stored_trial_balance,
    effective_journal_lines,
    get_account,
    post_journal,
    recompute_all_balances,
    reverse_journal,
    seed_default_chart,
    trial_balance,
)
from audit.models import AuditLog
from core.models import Period, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company(username="admin"):
    """شركة + مستخدم مدير. `username` قابل للتغيير: اختبار يحتاج شركة ثانية
    في نفس الحالة كان يصطدم بقيد «admin» المكرر (نفس نمط assets/hr)."""
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: تستات المحاسبة تُرحّل مستندات مؤرخة بالسنة السابقة،
    # فتُفتح فتراتها هنا (إعداد اختبارات فقط). الموديولات التي تقيس «لا فترة
    # لاحقة/سنة واحدة» تحذف السنة الإضافية في setUp بتاعها صراحةً.
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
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
            company=self.company,
            entry_date=self.today,
            description="قيد",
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
            company=self.company,
            entry_date=self.today,
            description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("10"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("10")},
            ],
        )
        self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_reversal_defaults_to_reversal_day_and_needs_that_period_open(self):
        # تاريخ في الماضي دائمًا: `date(self.today.year, 5, 15)` يصبح تاريخًا
        # مستقبليًا في أول يناير، و`reverse_journal` يأخذ max(اليوم، تاريخ
        # القيد) فيقع العكس في مايو التي أقفلها التست نفسه.
        original_date = datetime.date(self.today.year - 1, 5, 15)
        entry = post_journal(
            company=self.company,
            entry_date=original_date,
            description="إيراد مايو",
            lines=[
                {"account": self.cash, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        second = post_journal(
            company=self.company,
            entry_date=original_date,
            description="إيراد مايو ثانٍ",
            lines=[
                {"account": self.cash, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
        )
        # إقفال فترة الأصل لا يمنع العكس: العكس يقع في يوم العكس لا في مايو.
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=original_date,
            end_date__gte=original_date,
        ).update(is_closed=True)
        reversal = reverse_journal(entry, created_by=self.user)
        self.assertEqual(reversal.entry_date, self.today)

        # وإقفال فترة اليوم نفسه يمنع: لا فترة مفتوحة تستقبل العكس.
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.today,
            end_date__gte=self.today,
        ).update(is_closed=True)
        with self.assertRaises(ValueError):
            reverse_journal(second, created_by=self.user)
        second.refresh_from_db()
        self.assertEqual(second.status, JournalEntry.Status.POSTED)

    def test_closed_period_rejected(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.today,
            end_date__gte=self.today,
        ).update(is_closed=True)
        resp = self.client.post("/api/accounting/journals/", self._journal_body(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_trial_balance(self):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
        )
        # القيد بلا فرع (على مستوى الشركة) — يُطلب الميزان صراحة
        # بكل الفروع، فبلا ترويسة يكون النطاق فرع المستخدم.
        resp = self.client.get("/api/accounting/trial-balance/", HTTP_X_BRANCH="all")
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
            company=self.company,
            entry_date=self.today,
            description="مصروف",
            lines=[
                {"account": expense, "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            confirm_negative_treasury=True,
        )
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["6000"]["balance"], Decimal("2000"))
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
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
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 2)

    def test_reversal_of_reversal_restores(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيراد",
            lines=[
                {"account": self.cash, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["4000"]["balance"], Decimal("0"))
        # عكس قيد العكس نفسه يعيد الأثر الأصلي.
        reversal = JournalEntry.objects.get(reversal_of=entry)
        resp = self.client.post(f"/api/accounting/journals/{reversal.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["1000"]["balance"], Decimal("500"))
        self.assertEqual(rows["4000"]["balance"], Decimal("-500.00"))

    def test_reversal_in_closed_period_refused(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد",
            lines=[
                {"account": self.cash, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
        )
        create_fiscal_year(self.company, self.today.year)
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=self.today,
            end_date__gte=self.today,
        ).update(is_closed=True)
        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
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
        return self.client.post(
            "/api/accounting/opening-entry/",
            {
                "entry_date": str(self.today),
                "lines": lines,
            },
            format="json",
        )

    def test_status_reports_covered_openings(self):
        resp = self.client.get("/api/accounting/opening-entry/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["already_posted"])
        self.assertIn("1100", resp.data["excluded_codes"])
        self.assertIn("1000", resp.data["excluded_codes"])

    def test_balanced_opening_posts_against_3100(self):
        resp = self._post(
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["source_type"], "opening_entry")
        rows = {r["code"]: r for r in trial_balance(self.company)["rows"]}
        self.assertEqual(rows["1200"]["balance"], Decimal("5000"))
        self.assertEqual(rows["3100"]["balance"], Decimal("-5000"))

    def test_unbalanced_opening_refused(self):
        resp = self._post(
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "4000"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(JournalEntry.objects.filter(source_type="opening_entry").count(), 0)

    def test_opening_without_3100_refused(self):
        resp = self._post(
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "4000", "debit": "0", "credit": "5000"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_excluded_account_refused(self):
        resp = self._post(
            [
                {"account": "1100", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("1100", resp.data["detail"])

    def test_second_opening_refused(self):
        resp = self._post(
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post(
            [
                {"account": "1200", "debit": "100", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)


# ---------------------------------------------------------------------------
# الأرصدة الشهرية المخزّنة (حزمة C — البند 10).
# ---------------------------------------------------------------------------


class StoredBalanceTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    def _post(self, entry_date, debit_account, credit_account, amount):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار",
            lines=[
                {"account": debit_account, "debit": Decimal(str(amount)), "credit": Decimal("0")},
                {"account": credit_account, "debit": Decimal("0"), "credit": Decimal(str(amount))},
            ],
            # بعض قيود الاختبار تصرف من صندوق فارغ — تأكيد صريح.
            confirm_negative_treasury=True,
        )

    def test_post_updates_stored_month_balance(self):
        """ترحيل قيد يحدّث رصيد شهره المخزّن فورًا (الخطاف)."""
        d = datetime.date(2026, 3, 10)
        self._post(d, self.cash, self.revenue, 500)
        row = AccountPeriodBalance.objects.get(company=self.company, account=self.cash, year=2026, month=3)
        self.assertEqual(row.debit, Decimal("500"))
        self.assertEqual(row.credit, Decimal("0"))
        self.assertEqual(row.opening, Decimal("0"))
        self.assertEqual(row.closing, Decimal("500"))
        rev = AccountPeriodBalance.objects.get(company=self.company, account=self.revenue, year=2026, month=3)
        self.assertEqual(rev.credit, Decimal("500"))
        self.assertEqual(rev.closing, Decimal("-500.00"))

    def test_stored_equals_live_for_full_months(self):
        """المخزّن == الحي لنطاق شهور كاملة (شهرين متتاليين)."""
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        self._post(datetime.date(2026, 3, 20), self.expense, self.cash, 200)
        self._post(datetime.date(2026, 4, 5), self.cash, self.revenue, 300)
        live = trial_balance(
            self.company,
            date_from=datetime.date(2026, 3, 1),
            date_to=datetime.date(2026, 4, 30),
        )
        stored = _stored_trial_balance(
            self.company,
            date_from=datetime.date(2026, 3, 1),
            date_to=datetime.date(2026, 4, 30),
        )
        self.assertIsNotNone(stored, "الأرصدة المخزّنة لم تُستخدم رغم اكتمالها")
        self.assertEqual(stored, live)
        # trial_balance نفسه يرجع المخزّن.
        self.assertEqual(
            trial_balance(
                self.company,
                date_from=datetime.date(2026, 3, 1),
                date_to=datetime.date(2026, 4, 30),
            ),
            live,
        )

    def test_stored_trial_balance_equals_independent_live_ledger(self):
        """Stored rows match direct effective-lines aggregation.

        Unlike comparing _stored_trial_balance() with trial_balance() (which
        itself prefers stored rows), this recomputes opening/debit/credit
        directly from POSTED + REVERSED journal lines.
        """
        from django.db.models import Sum

        self._post(datetime.date(2026, 2, 10), self.cash, self.revenue, 700)
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        reversed_entry = self._post(datetime.date(2026, 3, 20), self.expense, self.cash, 200)
        reverse_journal(reversed_entry, entry_date=datetime.date(2026, 4, 5))
        self._post(datetime.date(2026, 4, 12), self.expense, self.cash, 125)

        date_from = datetime.date(2026, 3, 1)
        date_to = datetime.date(2026, 4, 30)
        lines = effective_journal_lines(self.company)
        opening_rows = (
            lines.filter(entry__entry_date__lt=date_from)
            .values("account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        opening = {
            row["account__code"]: (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))
            for row in opening_rows
        }
        period_rows = (
            lines.filter(entry__entry_date__gte=date_from, entry__entry_date__lte=date_to)
            .values("account__code", "account__name_ar", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
            .order_by("account__code")
        )
        expected_rows = []
        for row in period_rows:
            debit = row["debit"] or Decimal("0")
            credit = row["credit"] or Decimal("0")
            account_opening = opening.get(row["account__code"], Decimal("0"))
            if debit == 0 and credit == 0 and account_opening == 0:
                continue
            closing = account_opening + debit - credit
            expected_rows.append(
                {
                    "account": row["account__name_ar"],
                    "code": row["account__code"],
                    "kind": row["account__kind"],
                    "opening_balance": account_opening,
                    "opening_debit": account_opening if account_opening > 0 else Decimal("0"),
                    "opening_credit": -account_opening if account_opening < 0 else Decimal("0"),
                    "debit": debit,
                    "credit": credit,
                    "movement_debit": debit,
                    "movement_credit": credit,
                    "balance": closing,
                    "closing_balance": closing,
                    "closing_debit": closing if closing > 0 else Decimal("0"),
                    "closing_credit": -closing if closing < 0 else Decimal("0"),
                }
            )

        def section_total(field):
            return sum((row[field] for row in expected_rows), Decimal("0"))

        expected = {
            "rows": expected_rows,
            "totals": {
                "debit": section_total("movement_debit"),
                "credit": section_total("movement_credit"),
                "opening_debit": section_total("opening_debit"),
                "opening_credit": section_total("opening_credit"),
                "movement_debit": section_total("movement_debit"),
                "movement_credit": section_total("movement_credit"),
                "closing_debit": section_total("closing_debit"),
                "closing_credit": section_total("closing_credit"),
                "opening": {
                    "debit": section_total("opening_debit"),
                    "credit": section_total("opening_credit"),
                },
                "movement": {
                    "debit": section_total("movement_debit"),
                    "credit": section_total("movement_credit"),
                },
                "closing": {
                    "debit": section_total("closing_debit"),
                    "credit": section_total("closing_credit"),
                },
            },
        }
        stored = _stored_trial_balance(self.company, date_from=date_from, date_to=date_to)
        self.assertIsNotNone(stored)
        self.assertEqual(stored, expected)

    def test_opening_carries_from_prior_month(self):
        """رصيد الافتتاح لشهر أبريل = صافي مارس."""
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        self._post(datetime.date(2026, 4, 5), self.expense, self.cash, 200)
        row = AccountPeriodBalance.objects.get(company=self.company, account=self.cash, year=2026, month=4)
        self.assertEqual(row.opening, Decimal("500"))
        self.assertEqual(row.credit, Decimal("200"))
        self.assertEqual(row.closing, Decimal("300"))

    def test_partial_range_falls_back_to_live(self):
        """نطاق ليس شهورًا كاملة → None (رجوع حي)."""
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        self.assertIsNone(
            _stored_trial_balance(
                self.company,
                date_from=datetime.date(2026, 3, 10),
                date_to=datetime.date(2026, 3, 31),
            )
        )
        self.assertIsNone(_stored_trial_balance(self.company, None, None))

    def test_missing_stored_month_falls_back_to_live(self):
        """شهر فيه نشاط بلا صفوف مخزّنة (بيانات قديمة) → رجوع حي."""
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        AccountPeriodBalance.objects.filter(company=self.company, year=2026, month=3).delete()
        self.assertIsNone(
            _stored_trial_balance(
                self.company,
                date_from=datetime.date(2026, 3, 1),
                date_to=datetime.date(2026, 3, 31),
            )
        )
        # والحي ما زال صحيحًا.
        live = trial_balance(
            self.company,
            date_from=datetime.date(2026, 3, 1),
            date_to=datetime.date(2026, 3, 31),
        )
        self.assertEqual(Decimal(live["rows"][0]["debit"]), Decimal("500"))

    def test_reversal_updates_reversal_month_and_nets_zero(self):
        """عكس قيد يحدّث شهر قيد العكس، والمحصلة صفر (count both)."""
        entry = self._post(datetime.date(2026, 3, 10), self.expense, self.cash, 200)
        reverse_journal(entry, entry_date=datetime.date(2026, 3, 25))
        row = AccountPeriodBalance.objects.get(company=self.company, account=self.expense, year=2026, month=3)
        self.assertEqual(row.debit, Decimal("200"))
        self.assertEqual(row.credit, Decimal("200"))
        self.assertEqual(row.closing, Decimal("0"))
        stored = _stored_trial_balance(
            self.company,
            date_from=datetime.date(2026, 3, 1),
            date_to=datetime.date(2026, 3, 31),
        )
        live = trial_balance(
            self.company,
            date_from=datetime.date(2026, 3, 1),
            date_to=datetime.date(2026, 3, 31),
        )
        self.assertEqual(stored, live)

    def test_recompute_all_backfills(self):
        """إعادة الحساب الكاملة تعبّئ الشهور بعد حذف الصفوف."""
        self._post(datetime.date(2026, 3, 10), self.cash, self.revenue, 500)
        self._post(datetime.date(2026, 4, 5), self.cash, self.revenue, 300)
        AccountPeriodBalance.objects.filter(company=self.company).delete()
        months, rows = recompute_all_balances(self.company)
        self.assertEqual(months, 2)
        self.assertEqual(rows, 4)
        self.assertIsNotNone(
            _stored_trial_balance(
                self.company,
                date_from=datetime.date(2026, 3, 1),
                date_to=datetime.date(2026, 4, 30),
            )
        )


class NegativeTreasuryWarningTests(TestCase):
    """تحذير رصيد خزينة سالب: تأكيد صريح لا منع، ولا مرور بصمت."""

    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    def _spend_body(self, amount=500):
        return {
            "company": self.company.pk,
            "entry_date": str(self.today),
            "description": "صرف من الصندوق",
            "lines": [
                {"account": self.expense.pk, "debit": str(amount), "credit": "0"},
                {"account": self.cash.pk, "debit": "0", "credit": str(amount)},
            ],
        }

    def _post(self, debit_account, credit_account, amount, entry_date=None, **kwargs):
        return post_journal(
            company=self.company,
            entry_date=entry_date or self.today,
            description="قيد اختبار",
            lines=[
                {"account": debit_account, "debit": amount, "credit": 0},
                {"account": credit_account, "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            **kwargs,
        )

    def test_warning_without_confirm_posts_nothing(self):
        resp = self.client.post("/api/accounting/journals/", self._spend_body(), format="json")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        warning = resp.data["warnings"][0]
        self.assertEqual(warning["account_code"], "1000")
        self.assertEqual(Decimal(warning["current_balance"]), Decimal("0"))
        self.assertEqual(Decimal(warning["resulting_balance"]), Decimal("-500.00"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_confirm_header_posts_and_audits(self):
        resp = self.client.post(
            "/api/accounting/journals/",
            self._spend_body(),
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(resp.status_code, 201)
        audit = AuditLog.objects.get(company=self.company, action="confirm_negative_treasury")
        self.assertEqual(audit.user, self.user)
        self.assertEqual(audit.details["warnings"][0]["resulting_balance"], "-500.00")

    def test_positive_balance_posting_unaffected(self):
        self._post(self.cash, self.revenue, 1000)
        entry = self._post(self.expense, self.cash, 400)
        self.assertIsNotNone(entry.pk)
        self.assertFalse(AuditLog.objects.filter(company=self.company, action="confirm_negative_treasury").exists())

    def test_receipt_into_negative_balance_needs_no_confirm(self):
        self._post(self.expense, self.cash, 100, confirm_negative_treasury=True)
        # قبض يرفع رصيدًا سالبًا أصلًا — لا تحذير.
        self._post(self.cash, self.revenue, 50)

    def test_backdated_entry_warns_as_of_entry_date(self):
        # قبض لاحق يجعل الرصيد الحالي موجبًا، لكن الصرف بتاريخ أقدم
        # كان سالبًا في وقته — التحذير كما في تاريخ القيد.
        self._post(self.cash, self.revenue, 1000, entry_date=datetime.date(2026, 1, 10))
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            self._post(self.expense, self.cash, 100, entry_date=datetime.date(2026, 1, 5))
        self._post(
            self.expense,
            self.cash,
            100,
            entry_date=datetime.date(2026, 1, 5),
            confirm_negative_treasury=True,
        )

    def test_reversal_restoring_balance_and_reversal_into_negative(self):
        self._post(self.cash, self.revenue, 1000)
        spend = self._post(self.expense, self.cash, 400)
        reverse_journal(spend, created_by=self.user)
        balance = sum(
            line.debit - line.credit for line in effective_journal_lines(self.company).filter(account=self.cash)
        )
        self.assertEqual(balance, Decimal("1000"))
        # عكس قبض بعد صرف مبلغه يُنزل الصندوق تحت الصفر — تحذير.
        receipt = self._post(self.cash, self.revenue, 300)
        self._post(self.expense, self.cash, 1300)
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            reverse_journal(receipt, created_by=self.user)
        reverse_journal(receipt, created_by=self.user, confirm_negative_treasury=True)

    def test_treasury_payment_warning_confirm_and_audit(self):
        from treasury.models import TreasuryAccount, TreasuryTransaction
        from treasury.services import post_treasury_transaction

        branch = self.company.branches.filter(is_main=True).first()
        account = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash,
            current_balance=Decimal("50"),
            branch=branch,
        )
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_treasury_transaction(
                company=self.company,
                treasury_account=account,
                kind=TreasuryTransaction.Kind.PAYMENT,
                amount=80,
                transaction_date=self.today,
                created_by=self.user,
            )
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=80,
            transaction_date=self.today,
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        account.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal("-30"))
        audit = AuditLog.objects.get(
            company=self.company,
            action="confirm_negative_treasury",
            resource_type="treasury_transaction",
            object_id=txn.pk,
        )
        self.assertEqual(audit.user, self.user)


class StoredBalanceBackdatedTests(StoredBalanceTests):
    def test_backdated_january_journal_updates_february_opening(self):
        """قيد يناير رجعي بعد استخراج فبراير–مارس: ميزان فبراير وحده
        يجب أن يطابق الدفتر العام قبل القيد وبعده."""
        # رصيد يناير + حركة مارس فقط.
        self._post(datetime.date(2026, 1, 10), self.cash, self.revenue, 1000)
        self._post(datetime.date(2026, 3, 5), self.cash, self.revenue, 500)
        trial_balance(self.company, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 3, 31))
        # قيد رجعي في يناير بعد الاستخراج.
        self._post(datetime.date(2026, 1, 20), self.cash, self.revenue, 200)
        feb_after = trial_balance(self.company, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 2, 28))
        # ميزان فبراير وحده: لا حركة فيه، لكن رصيده الافتتاحي 1200
        # (رصيد الدفتر العام) يظهر في balance.
        by_code = {row["code"]: row for row in feb_after["rows"]}
        self.assertEqual(by_code["1000"]["balance"], Decimal("1200.00"))
        self.assertEqual(by_code["4000"]["balance"], Decimal("-1200.00"))
        # وميزان فبراير–مارس: افتتاح 1200 + حركة مارس 500 = 1700.
        feb_mar = trial_balance(self.company, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 3, 31))
        by_code = {row["code"]: row for row in feb_mar["rows"]}
        self.assertEqual(by_code["1000"]["balance"], Decimal("1700.00"))
        self.assertEqual(by_code["4000"]["balance"], Decimal("-1700.00"))
        self.assertEqual(feb_mar["totals"]["debit"], Decimal("500.00"))
        self.assertEqual(feb_mar["totals"]["credit"], Decimal("500.00"))
        self.assertEqual(
            feb_mar["totals"]["opening"],
            {"debit": Decimal("1200.00"), "credit": Decimal("1200.00")},
        )
        self.assertEqual(
            feb_mar["totals"]["movement"],
            {"debit": Decimal("500.00"), "credit": Decimal("500.00")},
        )
        self.assertEqual(
            feb_mar["totals"]["closing"],
            {"debit": Decimal("1700.00"), "credit": Decimal("1700.00")},
        )


class CrossCompanyJournalTests(TestCase):
    """قيد شركة A بحساب كائن مملوك لشركة B مرفوض — bulk_create يتجاوز
    تحقق save()، فالتحقق الصريح في post_journal هو الحارس الوحيد."""

    def setUp(self):
        self.company, self.user = make_company()
        # شركة ثانية بمدير مختلف (make_company تنشئ admin دائمًا).
        self.other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(self.other_company)
        self.today = datetime.date.today()

    def test_account_object_of_other_company_refused(self):
        foreign_cash = get_account(self.other_company, "1000")
        own_revenue = get_account(self.company, "4000")
        with self.assertRaisesMessage(ValueError, "لا ينتمي إلى هذه الشركة"):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="قيد عبر شركات",
                lines=[
                    {"account": foreign_cash, "debit": Decimal("100"), "credit": Decimal("0")},
                    {"account": own_revenue, "debit": Decimal("0"), "credit": Decimal("100")},
                ],
                created_by=self.user,
            )
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_account_code_of_other_company_resolves_within_own_company(self):
        own_cash = get_account(self.company, "1000")
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد بالكود",
            lines=[
                {"account": "1000", "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )
        self.assertEqual(entry.lines.get(account=own_cash).debit, Decimal("100"))
