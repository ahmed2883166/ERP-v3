"""عزل فرع الشيكات: القوائم والاستحقاق وإجراءات التحصيل/الارتداد/الإلغاء
محصورة في فرع المستخدم، وفرع حساب البنك يُفحص عند التحصيل حتى لو كان
الحساب محفوظًا على الشيك قبل الطلب."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from core.models import Branch, User
from modules.tests import make_company
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import create_cheque

BASE = "/api/cheques/cheques/"


class ChequeBranchIsolationTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch1 = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        roles = seed_default_roles(self.company)
        # محاسب في الفرع الأول فقط: عنده صلاحيات الشيكات كاملة بلا branch:all.
        self.accountant = User.objects.create_user(
            username="acc26a",
            password="Acc26a123",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch1,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch1)
        self.bank1 = self._bank("بنك الفرع الأول", self.branch1, "10000")
        self.bank2 = self._bank("بنك الفرع الثاني", self.branch2, "10000")
        self.customer = Customer.objects.create(
            company=self.company,
            name="عميل مشترك",
            opening_balance=Decimal("50000"),
        )
        self.today = datetime.date.today()
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)

    def _bank(self, name, branch, balance):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal(balance),
            current_balance=Decimal(balance),
        )

    def _cheque(self, branch, number, treasury_account=None, due_in_days=30):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=treasury_account,
            branch=branch,
            created_by=self.admin,
        )

    # -- القوائم ------------------------------------------------------------
    def test_list_shows_only_own_branch(self):
        self._cheque(self.branch1, "B1-1")
        self._cheque(self.branch2, "B2-1")
        resp = self.client.get(BASE, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        numbers = {row["cheque_number"] for row in resp.data["results"]}
        self.assertEqual(numbers, {"B1-1"})

    def test_admin_all_branches_header_shows_every_cheque(self):
        self._cheque(self.branch1, "B1-1")
        self._cheque(self.branch2, "B2-1")
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(BASE, HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        numbers = {row["cheque_number"] for row in resp.data["results"]}
        self.assertEqual(numbers, {"B1-1", "B2-1"})

    def test_legacy_cheque_without_branch_stays_visible(self):
        # الشيكات القديمة بلا فرع تظهر في كل الفروع كما كانت (لا نخفي
        # بيانات قائمة بلا نسبة).
        self._cheque(None, "OLD-1")
        resp = self.client.get(BASE, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        numbers = {row["cheque_number"] for row in resp.data["results"]}
        self.assertEqual(numbers, {"OLD-1"})

    def test_due_action_scoped_to_own_branch(self):
        self._cheque(self.branch1, "DUE-B1", due_in_days=0)
        self._cheque(self.branch2, "DUE-B2", due_in_days=0)
        resp = self.client.get(f"{BASE}due/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        numbers = {row["cheque_number"] for row in resp.data["due_today"]}
        self.assertEqual(numbers, {"DUE-B1"})

    # -- الإجراءات ----------------------------------------------------------
    def test_retrieve_other_branch_cheque_is_404(self):
        other = self._cheque(self.branch2, "B2-9")
        resp = self.client.get(f"{BASE}{other.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_clear_other_branch_cheque_is_404_and_posts_nothing(self):
        other = self._cheque(self.branch2, "B2-9", treasury_account=self.bank2)
        before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post(f"{BASE}{other.pk}/clear/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        other.refresh_from_db()
        self.assertEqual(other.status, Cheque.Status.PENDING)
        self.assertIsNone(other.journal_entry_id)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)

    def test_bounce_other_branch_cheque_is_404(self):
        other = self._cheque(self.branch2, "B2-9")
        resp = self.client.post(f"{BASE}{other.pk}/bounce/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        other.refresh_from_db()
        self.assertEqual(other.status, Cheque.Status.PENDING)

    def test_cancel_other_branch_cheque_is_404(self):
        other = self._cheque(self.branch2, "B2-9")
        resp = self.client.post(f"{BASE}{other.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        other.refresh_from_db()
        self.assertEqual(other.status, Cheque.Status.PENDING)

    # -- حساب البنك المحفوظ --------------------------------------------------
    def test_clear_rechecks_stored_account_branch(self):
        # حساب بنك فرع آخر محفوظ على الشيك قبل الطلب: كان يُستخدم بلا
        # إعادة فحص، فيحصّل مستخدم الفرع الأول على بنك الفرع الثاني.
        cheque = self._cheque(self.branch1, "B1-9", treasury_account=self.bank2)
        before = JournalEntry.objects.filter(company=self.company).count()
        resp = self.client.post(f"{BASE}{cheque.pk}/clear/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before)

    def test_clear_own_branch_stored_account_succeeds(self):
        cheque = self._cheque(self.branch1, "B1-10", treasury_account=self.bank1)
        resp = self.client.post(f"{BASE}{cheque.pk}/clear/", {"confirm_early_collection": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNotNone(cheque.journal_entry_id)
