"""fixes29: قيد الافتتاح يقفل الصف ويضبط الرصيد، وحساب 1020 يُفحص، وفرع الصندوق محفوظ.

14/15: `post_treasury_opening` كان يفحص القيد السابق بلا قفل (استدعاءان
       متزامنان يرحّلان قيدين)، والرصيد التشغيلي كان يُضبط في الـview لا
       في الخدمة.
16: حساب 1020 الموجود مسبقًا كان يُستخدم بأي نوع/حالة/ربط.
17: فرع الصندوق كان يُشتقّ من حساب التمويل في كل قراءة.
18: قائمة الصناديق كانت تحسب الرصيد بتجميع لكل صندوق (N+1).
19: مرشح نصي غير رقمي كان يرمي ValueError → 500.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account
from petty_cash.models import PettyCashFund
from petty_cash.services import _fund_branch_id
from petty_cash.tests import PettyCashTestBase, make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening


class TreasuryOpeningServiceTests(TestCase):
    """14/15: الخدمة تقفل الصف وتضبط الرصيد بنفسها."""

    def setUp(self):
        self.company, self.branch, self.user, _roles = make_company()

    def _account(self, opening="5000"):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق افتتاحي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal(opening),
        )

    def test_service_sets_current_balance_itself(self):
        account = self._account()
        self.assertEqual(account.current_balance, Decimal("0"))
        entry = post_treasury_opening(account, user=self.user)
        self.assertIsNotNone(entry)
        account.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal("5000"))

    def test_service_posts_once(self):
        account = self._account()
        post_treasury_opening(account, user=self.user)
        self.assertIsNone(post_treasury_opening(account, user=self.user))
        self.assertEqual(JournalEntry.objects.filter(source_type="treasury_opening").count(), 1)
        account.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal("5000"))

    def test_service_does_not_reset_balance_of_account_with_movements(self):
        account = self._account()
        account.current_balance = Decimal("5000")
        account.save(update_fields=["current_balance"])
        from accounting.models import JournalEntry as Entry

        self.assertFalse(Entry.objects.filter(source_type="treasury_opening").exists())
        # حركة قائمة على الحساب: الترحيل الافتتاحي المتأخر لا يصفّر الرصيد.
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("700"),
            transaction_date=datetime.date.today(),
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )
        account.refresh_from_db()
        balance_before = account.current_balance
        post_treasury_opening(account, user=self.user)
        account.refresh_from_db()
        self.assertEqual(account.current_balance, balance_before)


class PettyCashAccountKindTests(PettyCashTestBase):
    """16: حساب 1020 الموجود يُفحص نوعه/حالته/ربطه."""

    def _make_1020(self, **kwargs):
        defaults = {"company": self.company, "code": "1020", "name_ar": "صندوق النثريات", "kind": "asset"}
        defaults.update(kwargs)
        return ChartOfAccount.objects.create(**defaults)

    def _create_fund_response(self, code="PC-01"):
        body = {
            "name": "صندوق المكتب",
            "code": code,
            "custodian": self.emp.pk,
            "approved_amount": "10000",
            "initial_funding_amount": "10000",
            "funding_treasury_account": self.cash.pk,
            "funding_date": "2026-01-05",
        }
        return self.client.post("/api/petty_cash/funds/", body, format="json")

    def test_non_asset_1020_refused(self):
        self._make_1020(kind="expense")
        resp = self._create_fund_response()
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_inactive_1020_refused(self):
        self._make_1020(is_active=False)
        resp = self._create_fund_response()
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_1020_linked_to_treasury_account_refused(self):
        account = self._make_1020()
        TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة على 1020",
            kind=TreasuryAccount.Kind.CASH,
            account=account,
        )
        resp = self._create_fund_response()
        self.assertEqual(resp.status_code, 400, resp.content)


class PettyCashFundBranchTests(PettyCashTestBase):
    """17: فرع الصندوق محفوظ عند الإنشاء ولا يتبدّل بتغيير فرع حساب التمويل."""

    def setUp(self):
        super().setUp()
        # خزينة الأساس في PettyCashTestBase بلا فرع — نربطها بفرع للاختبار.
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(branch=self.branch)
        self.cash.refresh_from_db()

    def test_fund_branch_saved_from_funding_account(self):
        fund = self._create_fund()
        instance = PettyCashFund.objects.get(pk=fund["id"])
        self.assertEqual(instance.branch_id, self.branch.pk)
        self.assertEqual(_fund_branch_id(instance), self.branch.pk)

    def test_moving_funding_account_branch_does_not_move_fund(self):
        from core.models import Branch

        fund = self._create_fund()
        instance = PettyCashFund.objects.get(pk=fund["id"])
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        # نقل حساب التمويل لفرع آخر: تاريخ الصندوق يبقى على فرعه.
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(branch=other)
        self.cash.refresh_from_db()
        instance.refresh_from_db()
        self.assertEqual(_fund_branch_id(instance), self.branch.pk)
        expense = self._expense(fund["id"], amount="100")
        self.assertEqual(expense.status_code, 201, expense.content)
        entry = JournalEntry.objects.get(pk=expense.data["journal"])
        self.assertEqual(entry.branch_id, self.branch.pk)


class PettyCashListPerformanceTests(PettyCashTestBase):
    """18: رصيد القائمة بتجميع واحد لا بتجميع لكل صندوق."""

    def _query_count(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get("/api/petty_cash/funds/")
            self.assertEqual(resp.status_code, 200, resp.content)
            return len(ctx), resp

    def test_balance_matches_and_query_count_is_flat(self):
        self._create_fund(code="PC-01")
        count_one, resp_one = self._query_count()
        self._create_fund(code="PC-02")
        self._create_fund(code="PC-03")
        count_three, resp_three = self._query_count()
        # نفس عدد الاستعلامات مهما زاد عدد الصناديق (لا N+1).
        self.assertEqual(count_one, count_three)
        rows = {row["code"]: row for row in resp_three.data["results"]}
        self.assertEqual(Decimal(rows["PC-03"]["current_balance"]), Decimal("10000"))


class PettyCashFilterValidationTests(PettyCashTestBase):
    """19: مرشح غير رقمي = 400 لا 500."""

    def setUp(self):
        super().setUp()
        self.fund = self._create_fund()

    def test_non_numeric_custodian_is_400(self):
        resp = self.client.get("/api/petty_cash/funds/?custodian=abc")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_non_numeric_fund_filter_is_400(self):
        for path in (
            "/api/petty_cash/expenses/?fund=abc",
            "/api/petty_cash/settlements/?fund=abc",
            "/api/petty_cash/counts/?fund=abc",
            "/api/petty_cash/handovers/?fund=abc",
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 400, f"{path} → {resp.status_code}")

    def test_numeric_filters_still_work(self):
        resp = self.client.get(f"/api/petty_cash/expenses/?fund={self.fund['id']}")
        self.assertEqual(resp.status_code, 200, resp.content)
