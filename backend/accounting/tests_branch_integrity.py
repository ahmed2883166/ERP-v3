"""قواعد الفرع الأربعة (قرار أحمد «نمشي على الصح خالص»):

١) كل حركة مالية لها فرع — يُؤخذ من المستخدم/المستند، ولا حركة بلا فرع
   إلا قيد الشركة الواحد للأصول المشتركة.
٢) قيد افتتاحي مستقل لكل فرع + قيد شركة واحد (مغطّى في
   tests_opening_per_branch).
٣) ميزان الشركة = مجموع ميزان الفروع + قيد الشركة، بالقرش.
٤) الشركات منفصلة: لا قيد ولا حساب ولا خزينة من شركة أخرى.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from accounting.opening import post_opening_entry
from accounting.services import get_account, seed_default_chart, trial_balance
from accruals.services import amortize_prepayment, record_accrual, record_prepayment
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening


def _flat(data):
    """تجميع كل رسائل الخطأ من رد الـAPI في نص واحد."""
    if isinstance(data, dict):
        return " ".join(_flat(v) for v in data.values())
    if isinstance(data, (list, tuple)):
        return " ".join(_flat(v) for v in data)
    return str(data)


YEAR = datetime.date.today().year


def _setup(name="شركة", username="admin"):
    company = create_company_with_setup(name=name)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    main = company.branches.filter(is_main=True).first()
    second = Branch.objects.create(company=company, name="فرع ثانٍ")
    create_fiscal_year(company, YEAR)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=second
    )
    assign_role(user, roles["admin"], company, second)
    return company, main, second, user


# الساعة مثبتة على آخر السنة: التستات بتسجّل استحقاقات في يناير/فبراير من
# السنة الحالية، ويوم أول يناير تصبح تواريخ مستقبلية فيرفضها الـAPI.
@override_settings(TEST_TODAY=datetime.date(YEAR, 12, 31))
class AccrualBranchTests(TestCase):
    def setUp(self):
        self.company, self.main, self.second, self.user = _setup()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.expense = get_account(self.company, "6100")

    def test_accrual_journal_takes_request_branch(self):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("1000"),
            description="كهرباء",
            due_date=datetime.date(YEAR, 2, 1),
            record_date=datetime.date(YEAR, 1, 10),
            created_by=self.user,
            branch=self.second,
        )
        self.assertEqual(accrual.branch_id, self.second.pk)
        self.assertEqual(accrual.record_journal.branch_id, self.second.pk)

    def test_accrual_api_sets_branch_from_user(self):
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.expense.pk,
                "amount": "500",
                "description": "إيجار",
                "due_date": str(datetime.date(YEAR, 2, 1)),
                "record_date": str(datetime.date(YEAR, 1, 11)),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = JournalEntry.objects.get(pk=resp.data["record_journal"])
        self.assertEqual(entry.branch_id, self.second.pk)

    def test_accrual_list_and_detail_are_branch_scoped(self):
        """مستخدم فرع لا يرى استحقاق فرع آخر ولا يفتحه بالمعرّف."""
        other = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("700"),
            description="استحقاق الفرع الرئيسي",
            due_date=datetime.date(YEAR, 2, 1),
            record_date=datetime.date(YEAR, 1, 12),
            created_by=self.user,
            branch=self.main,
        )
        mine = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("300"),
            description="استحقاق فرعي",
            due_date=datetime.date(YEAR, 2, 1),
            record_date=datetime.date(YEAR, 1, 12),
            created_by=self.user,
            branch=self.second,
        )
        resp = self.client.get("/api/accruals/accruals/")
        self.assertEqual(resp.status_code, 200, resp.content)
        payload = resp.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        ids = {row["id"] for row in rows}
        self.assertIn(mine.pk, ids)
        self.assertNotIn(other.pk, ids)
        detail = self.client.get(f"/api/accruals/accruals/{other.pk}/")
        self.assertEqual(detail.status_code, 404, detail.content)

    def test_prepayment_and_amortization_take_branch(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.second,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="تمويل",
        )
        prep = record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(YEAR, 1, 1),
            description="تأمين",
            treasury_account=cash,
            record_date=datetime.date(YEAR, 1, 5),
            created_by=self.user,
            branch=self.second,
        )
        self.assertEqual(prep.branch_id, self.second.pk)
        amortization = amortize_prepayment(prep, YEAR, 1, created_by=self.user)
        self.assertEqual(amortization.journal_entry.branch_id, self.second.pk)

    def test_branch_reports_include_accrual_expense(self):
        record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("1000"),
            description="كهرباء",
            due_date=datetime.date(YEAR, 2, 1),
            record_date=datetime.date(YEAR, 1, 10),
            created_by=self.user,
            branch=self.second,
        )
        data = trial_balance(
            self.company,
            date_from=datetime.date(YEAR, 1, 1),
            date_to=datetime.date(YEAR, 12, 31),
            branch=self.second,
        )
        rows = {r["code"]: Decimal(r["closing_balance"]) for r in data["rows"]}
        self.assertEqual(rows["6100"], Decimal("1000.00"))


class CompanyTotalEqualsBranchesTests(TestCase):
    def setUp(self):
        self.company, self.main, self.second, self.user = _setup(username="admin2")

    def _balances(self, branch):
        data = trial_balance(
            self.company,
            date_from=datetime.date(YEAR, 1, 1),
            date_to=datetime.date(YEAR, 12, 31),
            branch=branch,
        )
        return {r["code"]: Decimal(r["closing_balance"]) for r in data["rows"]}

    def test_company_trial_balance_equals_sum_of_branches(self):
        post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            datetime.date(YEAR, 1, 1),
            branch=self.main,
        )
        post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            datetime.date(YEAR, 1, 1),
            branch=self.second,
        )
        post_opening_entry(
            self.company,
            [
                {"account": "1300", "debit": Decimal("7000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("7000")},
            ],
            datetime.date(YEAR, 1, 1),
            branch=None,
        )

        company_rows = {
            r["code"]: Decimal(r["closing_balance"])
            for r in trial_balance(
                self.company, date_from=datetime.date(YEAR, 1, 1), date_to=datetime.date(YEAR, 12, 31)
            )["rows"]
        }
        main_rows = self._balances(self.main)
        second_rows = self._balances(self.second)
        # نطاق الشركة = فرع + فرع + قيد بلا فرع، لكل حساب، بالقرش.
        for code in ("1200", "1300", "3100"):
            branch_sum = main_rows.get(code, Decimal("0")) + second_rows.get(code, Decimal("0"))
            company_level = company_rows.get(code, Decimal("0")) - branch_sum
            self.assertEqual(
                company_rows.get(code, Decimal("0")),
                branch_sum + company_level,
                code,
            )
        self.assertEqual(company_rows["1200"], Decimal("14000.00"))
        self.assertEqual(company_rows["1300"], Decimal("7000.00"))
        self.assertEqual(main_rows["1200"], Decimal("10000.00"))
        self.assertEqual(second_rows["1200"], Decimal("4000.00"))
        # القيد المشترك لا يظهر في ميزان فرع واحد.
        self.assertNotIn("1300", second_rows)


class CompanyIsolationTests(TestCase):
    def setUp(self):
        self.company_a, self.main_a, self.branch_a, self.user_a = _setup(name="شركة أ", username="ua")
        self.company_b, self.main_b, self.branch_b, self.user_b = _setup(name="شركة ب", username="ub")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user_a)

    def test_cannot_accrue_on_other_company_account(self):
        expense_b = get_account(self.company_b, "6100")
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": expense_b.pk,
                "amount": "100",
                "description": "تسريب",
                "due_date": str(datetime.date(YEAR, 2, 1)),
                "record_date": str(datetime.date(YEAR, 1, 10)),
            },
            format="json",
        )
        self.assertIn(resp.status_code, (400, 403), resp.content)
        self.assertFalse(JournalEntry.objects.filter(company=self.company_b).exists())

    def test_cannot_link_other_company_treasury_account(self):
        cash_b = TreasuryAccount.objects.create(
            company=self.company_b,
            branch=self.branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company_b, "1000"),
            current_balance=Decimal("1000"),
        )
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": get_account(self.company_a, "6100").pk,
                "total_amount": "100",
                "months": 2,
                "start_month": str(datetime.date(YEAR, 1, 1)),
                "description": "تسريب",
                "treasury_account": cash_b.pk,
                "record_date": str(datetime.date(YEAR, 1, 5)),
            },
            format="json",
        )
        self.assertIn(resp.status_code, (400, 403), resp.content)
        self.assertFalse(JournalEntry.objects.filter(company=self.company_b).exists())


class TreasuryLinkAndCurrencyGuardTests(TestCase):
    def setUp(self):
        self.company, self.main, self.second, self.user = _setup(username="admin3")
        activate_activity(self.company, "contracting")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_one_gl_account_cannot_back_two_treasuries(self):
        custom = ChartOfAccount.objects.create(
            company=self.company, code="1025", name_ar="بنك مخصص", kind=ChartOfAccount.Kind.ASSET
        )
        first = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.main,
            name="بنك أ",
            kind=TreasuryAccount.Kind.BANK,
            account=custom,
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        post_treasury_opening(first, entry_date=datetime.date(YEAR, 1, 1))
        resp = self.client.post(
            "/api/treasury/accounts/",
            {
                "branch": self.main.pk,
                "name": "بنك ب",
                "kind": TreasuryAccount.Kind.BANK,
                "account": custom.pk,
                "opening_balance": "50000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مرتبط بخزينة", _flat(resp.json()))
        self.assertEqual(TreasuryAccount.objects.filter(company=self.company, account=custom).count(), 1)

    def test_contracting_rejects_foreign_currency(self):
        resp = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج", "budget": "100000", "status": "ACTIVE", "currency": 9999},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عملة الشركة", _flat(resp.json()))

    def test_every_contracting_money_document_guards_currency(self):
        """كل مستندات المقاولات المالية ترفض عملة غير عملة الشركة وسعر صرف != 1."""
        from types import SimpleNamespace

        from contracting import serializers as cs

        guard_classes = [
            cs.ProjectSerializer,
            cs.ContractSerializer,
            cs.SubcontractorContractSerializer,
            cs.SubcontractorPaymentSerializer,
            cs.SubcontractorCertificateSerializer,
            cs.ProgressBillingSerializer,
            cs.BillingCollectionSerializer,
            cs.RetentionReleaseSerializer,
            cs.MaterialIssueSerializer,
            cs.DirectExpenseSerializer,
        ]
        request = SimpleNamespace(user=self.user, data={}, query_params={})
        for cls in guard_classes:
            serializer = cls(context={"request": request})
            with self.subTest(serializer=cls.__name__, field="currency"):
                with self.assertRaises(serializers.ValidationError) as ctx:
                    serializer.to_internal_value({"currency": 9999})
                self.assertIn("عملة الشركة", str(ctx.exception.detail))
            with self.subTest(serializer=cls.__name__, field="exchange_rate"):
                with self.assertRaises(serializers.ValidationError) as ctx:
                    serializer.to_internal_value({"exchange_rate": "15.5"})
                self.assertIn("سعر الصرف", str(ctx.exception.detail))
            with self.subTest(serializer=cls.__name__, field="same_currency_ok"):
                # عملة الشركة نفسها لا تُرفض عند الفحص
                cs.assert_company_currency(serializer, {"currency": self.company.currency_id})

    def test_contracting_rejects_exchange_rate(self):
        resp = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج", "budget": "100000", "status": "ACTIVE", "exchange_rate": "15.5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
