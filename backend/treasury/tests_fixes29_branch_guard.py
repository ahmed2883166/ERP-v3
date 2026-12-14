"""fixes29: فرع حساب الخزينة محروس عند التعديل، وتاريخ الافتتاحي يخرج 400 لا 500.

1) نقل حساب خزينة عليه حركات (أو تفريغه من فرعه) يترك القيود القديمة
   على فرعها وينقل الرصيد التشغيلي للفرع الجديد، فتخرج مطابقة الفرعين
   بفرق وهمي — يُرفض. ومستخدم محدود بفرع لا ينقل حسابًا خارج نطاقه.
2) تاريخ افتتاحي غير صالح كان يصل خامًا إلى assert_period_not_filed
   (استعلام ORM) فيرمي ValidationError غير ملتقطة → 500 بدل 400.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient, APIRequestFactory

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account
from core.models import Branch, User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

from .models import TreasuryAccount
from .serializers import TreasuryAccountSerializer
from .services import post_treasury_transaction, treasury_reconciliation
from .views import TreasuryAccountViewSet


class TreasuryAccountBranchGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="الإسكندرية")
        roles = seed_default_roles(self.company)
        # محاسب: يملك treasury:edit وبلا core:branch_all (مستخدم فرع محدود).
        self.accountant = User.objects.create_user(
            username="accountant",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق القاهرة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك القاهرة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        # حساب دليل شاغر لاختبارات الإنشاء (1000 و1010 مربوطان بالخزينتين أعلاه).
        self.spare = ChartOfAccount.objects.create(
            company=self.company, code="1025", name_ar="نقدية إنشاء", kind="asset"
        )
        self.today = datetime.date.today()
        self.client = APIClient()

    def _patch_branch(self, account, branch, user=None):
        self.client.force_authenticate(user=user or self.user)
        return self.client.patch(
            f"/api/treasury/accounts/{account.pk}/",
            {"branch": None if branch is None else branch.pk},
            format="json",
        )

    def _receipt(self, account, amount="1000"):
        post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )

    def _assert_reconciled(self, branch):
        rows = treasury_reconciliation(self.company, branch=branch)
        for row in rows:
            self.assertTrue(row["reconciled"], row)
        return rows

    def test_limited_user_cannot_move_account_with_movements_to_other_branch(self):
        self._receipt(self.cash)
        response = self._patch_branch(self.cash, self.branch2, user=self.accountant)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("branch", response.data)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.branch_id, self.branch.pk)
        # القيود القديمة على فرعها، والرصيد التشغيلي لم ينتقل: مطابقة
        # الفرعين ما زالت بلا فرق.
        line = self.cash.transactions.get().journal_entry.lines.first()
        self.assertEqual(line.branch_id, self.branch.pk)
        self._assert_reconciled(self.branch)
        self.assertEqual(treasury_reconciliation(self.company, branch=self.branch2), [])

    def test_limited_user_cannot_clear_branch_of_account_with_movements(self):
        self._receipt(self.cash)
        response = self._patch_branch(self.cash, None, user=self.accountant)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("branch", response.data)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.branch_id, self.branch.pk)

    def test_limited_user_cannot_move_account_without_movements_to_other_branch(self):
        response = self._patch_branch(self.bank, self.branch2, user=self.accountant)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("branch", response.data)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.branch_id, self.branch.pk)

    def test_all_branches_owner_can_move_account_without_movements(self):
        response = self._patch_branch(self.bank, self.branch2)
        self.assertEqual(response.status_code, 200, response.content)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.branch_id, self.branch2.pk)

    def test_all_branches_owner_cannot_move_account_with_movements(self):
        self._receipt(self.cash)
        response = self._patch_branch(self.cash, self.branch2)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("branch", response.data)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.branch_id, self.branch.pk)
        self.assertEqual(treasury_reconciliation(self.company, branch=self.branch2), [])
        self._assert_reconciled(self.branch)

    def test_same_branch_update_still_allowed_after_movements(self):
        self._receipt(self.cash)
        response = self._patch_branch(self.cash, self.branch, user=self.accountant)
        self.assertEqual(response.status_code, 200, response.content)

    def _create(self, branch, user):
        self.client.force_authenticate(user=user)
        return self.client.post(
            "/api/treasury/accounts/",
            {
                "name": "خزينة إنشاء",
                "kind": "CASH",
                "account": self.spare.pk,
                "branch": branch.pk,
                "opening_balance": "0",
            },
            format="json",
        )

    def test_limited_user_cannot_create_account_in_other_branch(self):
        response = self._create(self.branch2, self.accountant)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("branch", response.data)
        self.assertFalse(TreasuryAccount.objects.filter(name="خزينة إنشاء").exists())

    def test_limited_user_can_create_account_in_own_branch(self):
        response = self._create(self.branch, self.accountant)
        self.assertEqual(response.status_code, 201, response.content)
        account = TreasuryAccount.objects.get(pk=response.data["id"])
        self.assertEqual(account.branch_id, self.branch.pk)

    def test_all_branches_owner_can_create_account_in_any_branch(self):
        response = self._create(self.branch2, self.user)
        self.assertEqual(response.status_code, 201, response.content)
        account = TreasuryAccount.objects.get(pk=response.data["id"])
        self.assertEqual(account.branch_id, self.branch2.pk)


class TreasuryOpeningDateConversionTests(TestCase):
    """تاريخ الافتتاحي يُحوَّل في الواجهة قبل الخدمة.

    الحقل لا يُقبل من مسار API اليوم (فحص «حقل غير معروف» في
    core/serializers يرفض opening_date قبل perform_create)، فالحارس
    هنا دفاعي: أي مسار يصل منه التاريخ خامًا يُحوَّل قبل النداء،
    فيخرج تاريخ غير صالح 400 لا ValidationError من استعلام ORM.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.body = {
            "name": "صندوق جديد",
            "kind": "CASH",
            "account": get_account(self.company, "1000").pk,
            "branch": self.branch.pk,
            "opening_balance": "1000",
        }

    def _perform_create(self, opening_date):
        """perform_create مباشرة بجسم طلب فيه opening_date خام."""
        view = TreasuryAccountViewSet()
        raw = APIRequestFactory().post("/api/treasury/accounts/", {"opening_date": opening_date}, format="json")
        view.action_map = {"post": "create"}
        view.request = view.initialize_request(raw)
        view.request.user = self.user
        view.action = "create"
        view.format_kwarg = None
        view.kwargs = {}
        serializer = TreasuryAccountSerializer(data=self.body, context={"request": view.request})
        serializer.is_valid(raise_exception=True)
        view.perform_create(serializer)

    def test_invalid_opening_date_is_400_not_uncaught_orm_error(self):
        with self.assertRaises(DRFValidationError) as ctx:
            self._perform_create("2026-13-45")
        # التحقق صار في مسلسل الحقل: رسالة opening_date بدل opening_balance.
        self.assertTrue(
            "opening_balance" in ctx.exception.detail or "opening_date" in ctx.exception.detail,
            ctx.exception.detail,
        )
        # لا حساب نصف منشأ ولا قيد افتتاحي.
        self.assertEqual(TreasuryAccount.objects.count(), 0)
        self.assertFalse(JournalEntry.objects.filter(source_type="treasury_opening").exists())

    def test_valid_opening_date_posts_opening_entry_on_that_date(self):
        self._perform_create("2026-02-15")
        entry = JournalEntry.objects.get(source_type="treasury_opening")
        self.assertEqual(entry.entry_date, datetime.date(2026, 2, 15))

    def test_api_create_without_opening_date_still_works(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.post("/api/treasury/accounts/", dict(self.body), format="json")
        self.assertEqual(response.status_code, 201, response.content)
