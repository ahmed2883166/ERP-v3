"""اختبارات قيود إقفال السنة المالية + فحص ما قبل الإقفال.

القواعد المختبرة هنا:
- قيد إقفال واحد متوازن يصفّر الإيرادات والمصروفات في الأرباح المرحلة.
- إقفال مزدوج مرفوض؛ وإقفال بلا نشاط يغلق السنة دون قيد.
- أي مانع (قيد مسودة، فاتورة بانتظار الاعتماد...) يرفض الإقفال مع
  قائمة الموانع، وبعد معالجتها يُسمح بالإقفال.
- عكس قيد الإقفال يعيد فتح السنة ويعيد أرصدة الأرباح والخسائر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.closing import (
    close_fiscal_year,
    pre_close_check,
    preview_close,
    reopen_fiscal_year,
)
from accounting.models import JournalEntry
from accounting.services import post_journal, trial_balance
from accounting.tests import make_company
from core.models import User
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice


def _pl_journal(company, entry_date, revenue, expense):
    """قيدا أرباح وخسائر: إيراد مقابل نقد، ومصروف مقابل نقد."""
    if revenue:
        post_journal(
            company=company,
            entry_date=entry_date,
            description="إيراد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal(revenue)},
                {"account": "4000", "credit": Decimal(revenue)},
            ],
        )
    if expense:
        post_journal(
            company=company,
            entry_date=entry_date,
            description="مصروف اختبار",
            lines=[
                {"account": "6000", "debit": Decimal(expense)},
                {"account": "1000", "credit": Decimal(expense)},
            ],
            # مصروف أكبر من النقدية في اختبار الخسارة — تأكيد صريح.
            confirm_negative_treasury=True,
        )


class ClosingTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # سنة 2024 كاملة (12 فترة) لاختبار الإقفال بعيدًا عن السنة الحالية.
        self.fy24 = create_fiscal_year(self.company, 2024)
        self.june = datetime.date(2024, 6, 15)

    def _tb(self, year):
        data = trial_balance(
            self.company,
            date_from=datetime.date(year, 1, 1),
            date_to=datetime.date(year, 12, 31),
        )
        # ميزان المراجعة يستبعد الحسابات الصفرية — الغائب يُقرأ صفرًا.
        return {r["code"]: Decimal(r["balance"]) for r in data["rows"]}

    def test_preview_and_close_profit(self):
        _pl_journal(self.company, self.june, "1000", "400")
        prev = preview_close(self.company, self.fy24)
        self.assertTrue(prev["can_close"])
        self.assertEqual(prev["blockers"], [])
        self.assertEqual(len(prev["rows"]), 2)
        self.assertEqual(Decimal(prev["net_profit"]), Decimal("600"))
        fy, entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry)
        # ٣ سطور لا ٤: سطر الأرباح المرحلة (3200) صار سطرًا واحدًا لكل فرع
        # بدل سطر لكل حساب نتيجة (L-001، ١٩ ديسمبر) — نفس الأرصدة بلا تكرار.
        self.assertEqual(entry.lines.count(), 3)
        debit = sum((l.debit for l in entry.lines.all()), Decimal("0"))
        credit = sum((l.credit for l in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)  # قيد متوازن
        # سطر 3200 صار صافيًا واحدًا (L-001، ١٩ ديسمبر): 400 مدين المصروف
        # و1000 دائن الإيراد يتقاصّان في 600 دائن، فإجمالي المدين 1000
        # (إقفال الإيراد) لا 1400 — القيد متوازن والأرصدة كما هي.
        self.assertEqual(debit, Decimal("1000"))
        tb = self._tb(2024)
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("6000", Decimal("0")), Decimal("0"))
        # الأرباح المرحلة دائنة بصافي الربح 600.
        self.assertEqual(tb.get("3200"), Decimal("-600"))
        self.assertTrue(all(p.is_closed for p in self.fy24.periods.all()))
        self.assertEqual(self.fy24.closing_entry, entry)

    def test_close_loss_debits_retained_earnings(self):
        _pl_journal(self.company, self.june, "200", "500")
        fy, _ = close_fiscal_year(self.company, self.fy24, user=self.user)
        tb = self._tb(2024)
        self.assertEqual(tb.get("3200"), Decimal("300"))  # خسارة مدينة 300

    def test_close_reverse_balance_pl_accounts(self):
        # fixes9 بند 14: إيراد برصيد مدين (تسوية أكبر من الإيراد)
        # ومصروف برصيد دائن (استرداد أكبر من المصروف) — الإقفال
        # يقلب الجانب بدل مبلغ سالب يرفضه post_journal.
        post_journal(
            company=self.company,
            entry_date=self.june,
            description="تسوية إيراد",
            lines=[
                {"account": "4000", "debit": Decimal("300")},
                {"account": "1000", "credit": Decimal("300")},
            ],
            confirm_negative_treasury=True,
        )
        post_journal(
            company=self.company,
            entry_date=self.june,
            description="استرداد مصروف",
            lines=[
                {"account": "1000", "debit": Decimal("500")},
                {"account": "6000", "credit": Decimal("500")},
            ],
        )
        fy, entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)
        # سطر الأرباح المرحلة صار صافيًا واحدًا لكل فرع (L-001، ١٩ ديسمبر):
        # ٣٠٠ مدين على الإيراد و٥٠٠ دائن على المصروف يتقاصّان في سطر 3200،
        # فإجمالي المدين ٥٠٠ لا ٨٠٠ — القيد متوازن والأرصدة كما هي.
        self.assertEqual(debit, Decimal("500"))
        retained_lines = [line for line in entry.lines.all() if line.account.code == "3200"]
        self.assertEqual(len(retained_lines), 1)
        self.assertEqual(retained_lines[0].credit, Decimal("200"))
        self.assertEqual(retained_lines[0].debit, Decimal("0"))
        tb = self._tb(2024)
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("6000", Decimal("0")), Decimal("0"))
        # صافي: إيراد عكسي −300 − مصروف عكسي (−500) = ربح 200 دائن.
        self.assertEqual(tb.get("3200"), Decimal("-200"))

    def test_double_close_refused(self):
        close_fiscal_year(self.company, self.fy24, user=self.user)
        with self.assertRaises(ValueError):
            close_fiscal_year(self.company, self.fy24, user=self.user)

    def test_close_zero_activity_closes_without_entry(self):
        fy, entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)
        self.assertIsNone(entry)
        self.assertIsNone(fy.closing_entry)

    def test_close_blocked_by_draft_journal_then_allowed(self):
        draft = JournalEntry.objects.create(
            company=self.company,
            number="JE-DRAFT-1",
            entry_date=datetime.date(2024, 3, 1),
            status=JournalEntry.Status.DRAFT,
            description="قيد مسودة",
        )
        blockers = pre_close_check(self.company, self.fy24)
        self.assertEqual(len(blockers), 1)
        self.assertEqual(blockers[0]["kind"], "draft_journals")
        self.assertEqual(blockers[0]["count"], 1)
        with self.assertRaises(ValueError):
            close_fiscal_year(self.company, self.fy24, user=self.user)
        draft.delete()
        fy, _ = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)

    def test_close_blocked_by_pending_invoice_then_allowed(self):
        branch = self.company.branches.filter(is_main=True).first()
        customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        inv = SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=customer,
            number="INV-00001",
            invoice_date=datetime.date(2024, 3, 10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.PENDING_APPROVAL,
            total=Decimal("100"),
        )
        blockers = pre_close_check(self.company, self.fy24)
        kinds = [b["kind"] for b in blockers]
        self.assertIn("sales_invoices", kinds)
        with self.assertRaises(ValueError):
            close_fiscal_year(self.company, self.fy24, user=self.user)
        inv.delete()
        fy, _ = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)

    def test_reopen_restores_pl_and_periods(self):
        _pl_journal(self.company, self.june, "1000", "400")
        fy, entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        fy = reopen_fiscal_year(self.company, fy, user=self.user)
        self.assertFalse(fy.is_closed)
        self.assertIsNone(fy.closing_entry)
        tb = self._tb(2024)
        self.assertEqual(tb.get("4000"), Decimal("-1000"))
        self.assertEqual(tb.get("6000"), Decimal("400"))
        self.assertTrue(all(not p.is_closed for p in fy.periods.all()))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)

    def test_reopen_without_close_refused(self):
        with self.assertRaises(ValueError):
            reopen_fiscal_year(self.company, self.fy24, user=self.user)

    def test_close_api_returns_blockers_then_succeeds(self):
        JournalEntry.objects.create(
            company=self.company,
            number="JE-DRAFT-2",
            entry_date=datetime.date(2024, 5, 1),
            status=JournalEntry.Status.DRAFT,
            description="قيد مسودة",
        )
        url = f"/api/core/fiscal-years/{self.fy24.pk}/"
        resp = self.client.get(f"{url}preview_close/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["can_close"])
        self.assertEqual(resp.data["blockers"][0]["kind"], "draft_journals")
        resp = self.client.post(f"{url}close/?company={self.company.pk}", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("blockers", resp.data)
        JournalEntry.objects.filter(number="JE-DRAFT-2").delete()
        resp = self.client.post(f"{url}close/?company={self.company.pk}", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("closing_entry_number", resp.data)

    def test_close_requires_post_permission(self):
        branch = self.company.branches.filter(is_main=True).first()
        roles = seed_default_roles(self.company)
        viewer = User.objects.create_user(
            username="viewer1",
            password="x",
            role=User.Role.VIEWER,
            company=self.company,
            branch=branch,
        )
        assign_role(viewer, roles["viewer"], self.company, branch)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(f"/api/core/fiscal-years/{self.fy24.pk}/close/?company={self.company.pk}", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


class YearCycleTests(TestCase):
    """دورة سنة كاملة: إقفال 2026 ← فتح 2027 ← إعادة فتح 2026 ← إعادة إقفال.

    - افتتاحية 2027 (أصول/خصوم/حقوق ملكية) = إقفال 2026.
    - الأرباح المرحلة (3200) تشمل ربح 2026 مرة واحدة بالضبط.
    - إعادة الفتح تعيد نتيجة النشاط دون تكرار، وإعادة الإقفال لا
      تضاعفها.
    """

    def setUp(self):
        self.company, self.user = make_company()
        self.fy26 = create_fiscal_year(self.company, 2026)
        self.june26 = datetime.date(2026, 6, 15)
        self.end26 = datetime.date(2026, 12, 31)
        self.start27 = datetime.date(2027, 1, 1)

    def _activity_2026(self):
        # إيراد 250,000 نقدًا − مصروف 50,000 نقدًا = ربح 200,000،
        # + مخزون 20,000 مقابل مورّدين 20,000.
        _pl_journal(self.company, self.june26, "250000", "50000")
        post_journal(
            company=self.company,
            entry_date=self.june26,
            description="مخزون مقابل مورّد",
            lines=[
                {"account": "1200", "debit": Decimal("20000")},
                {"account": "2000", "credit": Decimal("20000")},
            ],
        )

    def _tb_cumulative(self, as_of):
        data = trial_balance(self.company, date_to=as_of)
        return {r["code"]: Decimal(r["balance"]) for r in data["rows"]}

    # السيناريو سنة 2026 كاملة وإعادة فتحها تعكس قيد الإقفال بتاريخ
    # 31/12/2026 — تثبيت «النهاردة» بعد نهاية السنة حتى لا يرفض حارس
    # المستقبل العكس لمجرد أن التشغيل قبل 31 ديسمبر.
    @override_settings(TEST_TODAY=datetime.date(2027, 1, 15))
    def test_full_year_cycle(self):
        from accounting.closing import close_fiscal_year, reopen_fiscal_year
        from reports.services import balance_sheet, income_statement

        self._activity_2026()
        bs_before = balance_sheet(self.company, self.end26)
        self.assertTrue(bs_before["balanced"], bs_before)
        self.assertEqual(Decimal(bs_before["assets"]), Decimal("220000.00"))
        self.assertEqual(Decimal(bs_before["liabilities"]), Decimal("20000.00"))
        self.assertEqual(Decimal(bs_before["net_income"]), Decimal("200000.00"))

        # إقفال سنة لم تنتهِ (2026 تُقفل قبل 31 ديسمبر) مسموح فقط بمعامل
        # صريح ومن مشرف عام — السلوك الجديد المحمي بهذا الاختبار.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        fy, entry = close_fiscal_year(self.company, self.fy26, user=self.user, allow_early_close=True)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry)
        closing_bs = balance_sheet(self.company, self.end26)
        self.assertTrue(closing_bs["balanced"], closing_bs)
        self.assertEqual(Decimal(closing_bs["assets"]), Decimal("220000.00"))
        self.assertEqual(Decimal(closing_bs["liabilities"]), Decimal("20000.00"))
        self.assertEqual(Decimal(closing_bs["equity"]), Decimal("200000.00"))
        self.assertEqual(Decimal(closing_bs["net_income"]), Decimal("0.00"))
        # الأرباح المرحلة دائنة بالربح مرة واحدة.
        self.assertEqual(self._tb_cumulative(self.end26).get("3200"), Decimal("-200000"))

        # فتح 2027: الافتتاحية = إقفال 2026، بلا نشاط بعد.
        create_fiscal_year(self.company, 2027)
        opening_bs = balance_sheet(self.company, self.start27)
        self.assertTrue(opening_bs["balanced"], opening_bs)
        for key in ("assets", "liabilities", "equity", "total_equity"):
            self.assertEqual(Decimal(opening_bs[key]), Decimal(closing_bs[key]), key)
        self.assertEqual(self._tb_cumulative(self.start27).get("3200"), Decimal("-200000"))
        self.assertEqual(
            income_statement(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 12, 31))["net_income"],
            "0.00",
        )

        # إعادة فتح 2026: نتيجة النشاط تعود دون تكرار.
        reopen_fiscal_year(self.company, self.fy26, user=self.user)
        reopened_bs = balance_sheet(self.company, self.end26)
        self.assertEqual(Decimal(reopened_bs["net_income"]), Decimal("200000.00"))
        self.assertEqual(Decimal(reopened_bs["equity"]), Decimal("0.00"))
        self.assertEqual(self._tb_cumulative(self.end26).get("3200", Decimal("0")), Decimal("0"))
        self.assertEqual(
            Decimal(income_statement(self.company, datetime.date(2026, 1, 1), self.end26)["net_income"]),
            Decimal("200000.00"),
        )

        # إعادة الإقفال: الربح في 3200 مرة واحدة لا مرتين.
        fy, entry2 = close_fiscal_year(self.company, self.fy26, user=self.user, allow_early_close=True)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry2)
        self.assertNotEqual(entry2.pk, entry.pk)
        self.assertEqual(self._tb_cumulative(self.end26).get("3200"), Decimal("-200000"))
        reclosed_bs = balance_sheet(self.company, self.end26)
        self.assertTrue(reclosed_bs["balanced"], reclosed_bs)
        self.assertEqual(Decimal(reclosed_bs["equity"]), Decimal("200000.00"))
        self.assertEqual(Decimal(reclosed_bs["net_income"]), Decimal("0.00"))
        self.assertEqual(
            Decimal(income_statement(self.company, datetime.date(2026, 1, 1), self.end26)["net_income"]),
            Decimal("200000.00"),
        )
        # افتتاحية 2027 بعد إعادة الإقفال لم تتغير.
        opening_bs2 = balance_sheet(self.company, self.start27)
        for key in ("assets", "liabilities", "equity", "total_equity"):
            self.assertEqual(Decimal(opening_bs2[key]), Decimal(closing_bs[key]), key)
