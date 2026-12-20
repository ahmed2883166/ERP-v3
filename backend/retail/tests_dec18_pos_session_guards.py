"""M-037 (جزءان): إقفال وردية الغير بضابط، وحساب وردية على فرعها.

العيب على الكود:
- `PosSessionViewSet.close` كان يقبل إقفال أي وردية من أي مستخدم يملك
  `retail:post` — فيعدّل درج غيره ومطابقته.
- `perform_create` كان يقبل حساب خزينة بلا فرع، وحساب بلا فرع يظهر في كل
  الفروع فيُعدّ درجه في كل وردية (عدّ مزدوج).

الجزء الثالث من البند (وردية للكاشير/الدرج بدل وردية للفرع كله) تغيير
نموذج/ميزة: يحتاج قرار أحمد — مسجّل كخارج نطاق الباتش.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession
from retail.tests import make_company
from treasury.models import TreasuryAccount

SESSIONS_URL = "/api/retail/pos-sessions/"


def _backfill_drawer_migration():
    """هجرة تعبئة فرع درج نقطة البيع — تُوجد بالاسم لا بالرقم.

    رقم الهجرة يتغيّر مع كل هجرة تُدرج قبله (كان 0058 وصار غيره)، والتست
    الذي يستوردها برقمها ينكسر بلا أي تغيير في السلوك. البحث بالاسم يبقي
    التست يقيس الهجرة نفسها مهما تغيّر رقمها.
    """
    import pkgutil
    from importlib import import_module

    import retail.migrations as package

    for info in pkgutil.iter_modules(package.__path__):
        if "backfill_pos_drawer_branch" in info.name:
            return import_module(f"retail.migrations.{info.name}")
    raise AssertionError("هجرة backfill_pos_drawer_branch غير موجودة في retail.migrations")


class PosSessionGuardsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
            branch=cls.branch,
        )
        roles = seed_default_roles(cls.company)
        # كاشير آخر بلا صلاحية اعتماد المبيعات.
        cls.cashier = User.objects.create_user(
            username="pos-cashier",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.cashier, roles["sales"], cls.company, cls.branch)
        # مشرف يملك ترحيل واعتماد المبيعات (بلا «كل الفروع»).
        supervisor_role = Role.objects.create(company=cls.company, code="pos_supervisor", name_ar="مشرف نقطة بيع")
        for module_code, action in (("retail", "post"), ("retail", "approve"), ("retail", "view")):
            RolePermission.objects.create(
                role=supervisor_role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        cls.supervisor = User.objects.create_user(
            username="pos-supervisor",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.supervisor, supervisor_role, cls.company, cls.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _open_session(self, opened_by):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("500"),
            opened_by=opened_by,
        )

    def test_cashier_cannot_close_someone_elses_session(self):
        session = self._open_session(self.supervisor)

        resp = self._client(self.cashier).post(
            f"{SESSIONS_URL}{session.pk}/close/", {"counted_cash": "500"}, format="json"
        )

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("اعتماد المبيعات", str(resp.data["detail"]))
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.OPEN)

    def test_approver_can_close_someone_elses_session(self):
        session = self._open_session(self.cashier)

        resp = self._client(self.supervisor).post(
            f"{SESSIONS_URL}{session.pk}/close/", {"counted_cash": "500"}, format="json"
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.CLOSED)

    def test_owner_can_close_own_session(self):
        session = self._open_session(self.user)

        resp = self._client(self.user).post(
            f"{SESSIONS_URL}{session.pk}/close/", {"counted_cash": "500"}, format="json"
        )

        self.assertEqual(resp.status_code, 200, resp.content)

    def test_session_account_without_branch_is_rejected(self):
        branchless = TreasuryAccount.objects.create(
            company=self.company,
            name="درج بلا فرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )

        # وردية سابقة مغلقة على الحساب: استثناء الإعداد الأول لم يبق قائمًا،
        # وفي نفس الوقت مفيش درج مفتوح يحجب الفحص.
        PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=branchless,
            opening_balance=Decimal("0"),
            status=PosSession.Status.CLOSED,
            closed_at=timezone.now(),
        )

        resp = self._client(self.user).post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": branchless.pk, "opening_balance": "0"},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع الوردية", str(resp.data))
        # الوردية السابقة وحدها على الحساب — لا وردية مفتوحة جديدة.
        self.assertEqual(PosSession.objects.filter(treasury_account=branchless).count(), 1)

    def test_session_account_on_another_branch_is_rejected(self):
        other_branch = self.company.branches.create(name="فرع تالت")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="درج فرع تاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
            branch=other_branch,
        )

        resp = self._client(self.user).post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": other_cash.pk, "opening_balance": "0"},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PosSession.objects.filter(treasury_account=other_cash).exists())

    def test_two_drawers_can_be_open_in_the_same_branch(self):
        """وردية لكل درج: درجان مختلفان في فرع واحد = ورديتان مفتوحتان."""
        second_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="درج تاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
            branch=self.branch,
        )
        client = self._client(self.user)
        first = client.post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "0"},
            format="json",
        )
        second = client.post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": second_cash.pk, "opening_balance": "0"},
            format="json",
        )

        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(
            PosSession.objects.filter(company=self.company, branch=self.branch, status=PosSession.Status.OPEN).count(),
            2,
        )

    def test_same_drawer_cannot_open_two_sessions(self):
        client = self._client(self.user)
        first = client.post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "0"},
            format="json",
        )
        second = client.post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "0"},
            format="json",
        )

        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("درج مفتوح", str(second.data))

    def test_single_branch_setup_with_branchless_drawer_is_allowed(self):
        """استثناء الإعداد الأول: شركة بفرع واحد وحساب درج بلا فرع ولا وردية سابقة."""
        branchless = TreasuryAccount.objects.create(
            company=self.company,
            name="درج مركزي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )

        resp = self._client(self.user).post(
            SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": branchless.pk, "opening_balance": "0"},
            format="json",
        )

        self.assertEqual(resp.status_code, 201, resp.content)

    def test_session_without_treasury_account_is_rejected(self):
        """وردية بلا حساب خزينة تُرفض — كان الحارس بيتخطى الحالة دي."""
        resp = self._client(self.user).post(
            SESSIONS_URL, {"branch": self.branch.pk, "opening_balance": "0"}, format="json"
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب خزينة", str(resp.data))

    def test_backfill_migration_links_existing_drawer_to_its_branch(self):
        """هجرة التعبئة: حساب درج بلا فرع مستخدم في وردية ياخد فرعها."""
        from django.apps import apps as global_apps

        branchless = TreasuryAccount.objects.create(
            company=self.company,
            name="درج قديم",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        PosSession.objects.create(
            company=self.company, branch=self.branch, treasury_account=branchless, opening_balance=Decimal("0")
        )

        migration = _backfill_drawer_migration()
        migration.forwards(global_apps, None)

        branchless.refresh_from_db()
        self.assertEqual(branchless.branch_id, self.branch.pk)

    def test_backfill_migration_logs_drawer_used_on_two_branches(self):
        """حساب درج استُخدم في ورديتين على فرعين: ياخد فرع الأقدم، والتعارض يتسجل.

        كانت الهجرة تختار أول وردية بصمت وتمرّ، فيبقى فرع الحساب غلط على
        إحدى الورديتين بلا أثر يراجعه المالك.
        """
        from django.apps import apps as global_apps

        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع تاني")
        branchless = TreasuryAccount.objects.create(
            company=self.company,
            name="درج مشترك",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        PosSession.objects.create(
            company=self.company, branch=self.branch, treasury_account=branchless, opening_balance=Decimal("0")
        )
        second = PosSession.objects.create(
            company=self.company,
            branch=other_branch,
            treasury_account=branchless,
            opening_balance=Decimal("0"),
        )

        migration = _backfill_drawer_migration()
        with self.assertLogs(migration.__name__, level="WARNING") as logs:
            migration.forwards(global_apps, None)

        branchless.refresh_from_db()
        self.assertEqual(branchless.branch_id, self.branch.pk)
        output = "\n".join(logs.output)
        self.assertIn(str(branchless.pk), output)
        self.assertIn("أكثر من فرع", output)
        self.assertIn(f"({second.pk}, {other_branch.pk})", output)
