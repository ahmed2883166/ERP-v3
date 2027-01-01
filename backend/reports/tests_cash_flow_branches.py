"""تدفقات نقدية على فرعين + دورة الإقفال: تحويل بين فرعين، عكس داخل
الفترة وبعدها، وإقفال/إعادة فتح سنة بفرعين.

قاعدة الحساب: رصيد أول الفترة + صافي التدفق = رصيد آخر الفترة،
و`check_difference` صفر في تقرير كل فرع وتقرير الشركة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.services import (
    get_account,
    post_journal,
    reverse_journal,
    seed_default_chart,
    trial_balance,
)
from accruals.services import record_accrual
from core.test_support import drop_older_fiscal_years
from core.test_support import open_rollover_periods
from core.models import Branch, FiscalYear, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from reports.services import cash_flow

Y = datetime.date.today().year
D1 = datetime.date(Y, 1, 1)
D2 = datetime.date(Y, 12, 31)


def _setup(username):
    company = create_company_with_setup(name="شركة تدفقات")
    # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    main = company.branches.filter(is_main=True).first()
    second = Branch.objects.create(company=company, name="فرع ثانٍ")
    create_fiscal_year(company, Y)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=second
    )
    assign_role(user, roles["admin"], company, second)
    return company, main, second, user


def _net(rows, code):
    for row in rows:
        if row["code"] == code:
            return Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)
    return Decimal("0")


# الساعة مثبتة على آخر السنة: التستات بتحرّك العكس إلى يونيو من السنة
# الحالية، ويوم أول يناير يُرفض كتاريخ مستقبلي.
@override_settings(TEST_TODAY=datetime.date(Y, 12, 31))
class BranchCashFlowTests(TestCase):
    def setUp(self):
        self.company, self.main, self.second, self.user = _setup("cf1")
        self.cash = get_account(self.company, "1000")
        self.bank = get_account(self.company, "1010")
        self.equity = get_account(self.company, "3100")
        self.revenue = get_account(self.company, "4100")

    def _post(self, date, description, lines, branch=None, source_type=""):
        return post_journal(
            company=self.company,
            entry_date=date,
            description=description,
            lines=lines,
            branch=branch,
            source_type=source_type,
            created_by=self.user,
        )

    def _capital(self, amount=Decimal("20000"), branch=None):
        branch = branch if branch is not None else self.main
        return self._post(
            datetime.date(Y, 1, 2),
            "رأس المال",
            [
                {"account": self.cash, "debit": amount, "credit": Decimal("0"), "branch": branch},
                {"account": self.equity, "debit": Decimal("0"), "credit": amount, "branch": branch},
            ],
            branch=branch,
        )

    def _transfer(self, amount, date=None, src=None, dst=None):
        src = src if src is not None else self.main
        dst = dst if dst is not None else self.second
        return self._post(
            date or datetime.date(Y, 2, 1),
            "تحويل بين الفرعين",
            [
                {"account": self.cash, "debit": amount, "credit": Decimal("0"), "branch": dst},
                {"account": self.cash, "debit": Decimal("0"), "credit": amount, "branch": src},
            ],
            source_type="treasury_transfer",
        )

    def _assert_balanced(self, cf, label):
        self.assertEqual(cf["check_difference"], "0.00", f"{label}: {cf}")
        self.assertEqual(
            Decimal(cf["opening_cash"]) + Decimal(cf["net_cash_flow"]),
            Decimal(cf["closing_cash"]),
            label,
        )

    def test_transfer_between_branches_shows_in_both_reports(self):
        self._capital()
        self._transfer(Decimal("5000"))
        main_cf = cash_flow(self.company, D1, D2, branch=self.main)
        second_cf = cash_flow(self.company, D1, D2, branch=self.second)
        self.assertEqual(main_cf["transfers"]["outflows"], "5000.00")
        self.assertEqual(main_cf["transfers"]["inflows"], "0.00")
        self.assertEqual(second_cf["transfers"]["inflows"], "5000.00")
        self.assertEqual(second_cf["transfers"]["outflows"], "0.00")
        self.assertEqual(main_cf["closing_cash"], "15000.00")
        self.assertEqual(second_cf["closing_cash"], "5000.00")
        self._assert_balanced(main_cf, "الفرع الرئيسي")
        self._assert_balanced(second_cf, "الفرع الثاني")
        company_cf = cash_flow(self.company, D1, D2)
        self.assertEqual(company_cf["transfers"]["net"], "0.00")
        self.assertEqual(company_cf["net_cash_flow"], "20000.00")
        self.assertEqual(company_cf["closing_cash"], "20000.00")
        self._assert_balanced(company_cf, "الشركة")

    def test_transfer_within_one_branch_keeps_net_flow(self):
        self._capital()
        self._transfer(Decimal("4000"), src=self.main, dst=self.main)
        main_cf = cash_flow(self.company, D1, D2, branch=self.main)
        self.assertEqual(main_cf["transfers"]["inflows"], "4000.00")
        self.assertEqual(main_cf["transfers"]["outflows"], "4000.00")
        self.assertEqual(main_cf["transfers"]["net"], "0.00")
        self.assertEqual(main_cf["net_cash_flow"], "20000.00")
        self.assertEqual(main_cf["closing_cash"], "20000.00")
        self._assert_balanced(main_cf, "الفرع الرئيسي")

    def test_reversal_within_same_period_nets_zero(self):
        entry = self._post(
            datetime.date(Y, 3, 1),
            "تحصيل",
            [
                {"account": self.cash, "debit": Decimal("1000"), "credit": Decimal("0"), "branch": self.second},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("1000"), "branch": self.second},
            ],
            branch=self.second,
        )
        reverse_journal(entry, created_by=self.user)
        cf = cash_flow(self.company, D1, D2, branch=self.second)
        self.assertEqual(cf["operating"]["inflows"], "1000.00")
        self.assertEqual(cf["operating"]["outflows"], "1000.00")
        self.assertEqual(cf["net_cash_flow"], "0.00")
        self.assertEqual(cf["closing_cash"], "0.00")
        self._assert_balanced(cf, "الفرع الثاني")

    def test_reversal_in_later_period_lands_in_its_own_period(self):
        entry = self._post(
            datetime.date(Y, 2, 10),
            "تحصيل فبراير",
            [
                {"account": self.cash, "debit": Decimal("1500"), "credit": Decimal("0"), "branch": self.second},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("1500"), "branch": self.second},
            ],
            branch=self.second,
        )
        reverse_journal(entry, entry_date=datetime.date(Y, 6, 10), created_by=self.user)
        first = cash_flow(self.company, datetime.date(Y, 1, 1), datetime.date(Y, 5, 31), branch=self.second)
        self.assertEqual(first["net_cash_flow"], "1500.00")
        self.assertEqual(first["closing_cash"], "1500.00")
        self._assert_balanced(first, "يناير–مايو")
        second = cash_flow(self.company, datetime.date(Y, 6, 1), datetime.date(Y, 12, 31), branch=self.second)
        self.assertEqual(second["opening_cash"], "1500.00")
        self.assertEqual(second["net_cash_flow"], "-1500.00")
        self.assertEqual(second["closing_cash"], "0.00")
        self._assert_balanced(second, "يونيو–ديسمبر")
        full = cash_flow(self.company, D1, D2, branch=self.second)
        self.assertEqual(full["net_cash_flow"], "0.00")
        self._assert_balanced(full, "السنة كاملة")


# السيناريو كله داخل سنة Y وإقفالها آخرها: «اليوم» مثبّت على 31/12 حتى لا
# يرفض حارس المستقبل عكسَ قيد الإقفال المؤرخ بنهاية السنة قبل أن تأتي في
# التقويم الحقيقي (الإقفال نفسه يُشغَّل بتثبيت 1/1 من السنة التالية).
@override_settings(TEST_TODAY=datetime.date(Y, 12, 31))
class ClosingAcrossBranchesTests(TestCase):
    def _close_after_year_end(self):
        year = self._fy()
        with override_settings(TEST_TODAY=year.end_date + datetime.timedelta(days=1)):
            drop_older_fiscal_years(self.company, year)
            return close_fiscal_year(self.company, year, user=self.user)

    def setUp(self):
        self.company, self.main, self.second, self.user = _setup("cf2")
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4100")
        self._post(
            datetime.date(Y, 3, 1),
            "مبيعات الرئيسي",
            [
                {"account": self.cash, "debit": Decimal("5000"), "credit": Decimal("0"), "branch": self.main},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("5000"), "branch": self.main},
            ],
            branch=self.main,
        )
        self.accrual = record_accrual(
            company=self.company,
            expense_account=get_account(self.company, "6100"),
            amount=Decimal("3000"),
            description="مصروف فرع ثانٍ",
            due_date=datetime.date(Y, 12, 31),
            record_date=datetime.date(Y, 3, 2),
            created_by=self.user,
            branch=self.second,
        )

    def _post(self, date, description, lines, branch=None):
        return post_journal(
            company=self.company,
            entry_date=date,
            description=description,
            lines=lines,
            branch=branch,
            created_by=self.user,
        )

    def _tb(self, branch):
        return trial_balance(self.company, D1, D2, branch=branch)["rows"]

    def _assert_company_equals_branches(self):
        main_rows = self._tb(self.main)
        second_rows = self._tb(self.second)
        company_rows = self._tb(None)
        codes = {r["code"] for r in main_rows + second_rows + company_rows}
        for code in codes:
            self.assertEqual(
                _net(company_rows, code),
                _net(main_rows, code) + _net(second_rows, code),
                f"الحساب {code}: ميزان الشركة لا يساوي مجموع الفرعين",
            )

    def _fy(self):
        return FiscalYear.objects.get(company=self.company, start_date__year=Y)

    def test_close_moves_profit_to_retained_per_branch(self):
        self._assert_company_equals_branches()
        self._close_after_year_end()
        self._assert_company_equals_branches()
        self.assertEqual(_net(self._tb(None), "4100"), Decimal("0"))
        self.assertEqual(_net(self._tb(None), "6100"), Decimal("0"))
        self.assertEqual(_net(self._tb(self.main), "3200"), Decimal("-5000"))
        self.assertEqual(_net(self._tb(self.second), "3200"), Decimal("3000"))
        self.assertEqual(_net(self._tb(None), "3200"), Decimal("-2000"))

    def test_reopen_restores_branch_balances(self):
        self._close_after_year_end()
        fy = self._fy()
        fy.refresh_from_db()
        reopen_fiscal_year(self.company, fy, user=self.user)
        self._assert_company_equals_branches()
        self.assertEqual(_net(self._tb(self.main), "4100"), Decimal("-5000"))
        self.assertEqual(_net(self._tb(self.second), "6100"), Decimal("3000"))
        self.assertEqual(_net(self._tb(None), "3200"), Decimal("0"))

    def test_reversal_after_reopen_takes_the_document_branch(self):
        self._close_after_year_end()
        fy = self._fy()
        fy.refresh_from_db()
        reopen_fiscal_year(self.company, fy, user=self.user)
        reversal = reverse_journal(self.accrual.record_journal, created_by=self.user)
        self.assertEqual(reversal.branch_id, self.second.pk)
        self.assertEqual(_net(self._tb(self.second), "6100"), Decimal("0"))
        self.assertEqual(_net(self._tb(self.second), "2120"), Decimal("0"))
        self._assert_company_equals_branches()
