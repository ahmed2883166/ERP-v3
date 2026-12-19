"""M-037 (جزء الإغلاق) — إغلاق وردية فتحها غيرك يحتاج صلاحية على كل الفروع.

الوردية مسؤولية من عمل عليها: مطابقة الدرج وكتابة الفرق باسمه. كان
``close`` مفتوحًا لكل من يملك ``retail:post`` في الفرع، فيغلق كاشير وردية
زميله ويكتب فرق العجز/الزيادة في سجل غيره بلا ضابط. القاعدة الآن: يغلقها
من فتحها، أو مدير على كل الفروع (المسؤول عن الفرع).

ملاحظة: وردية لكل (فرع) لا لكل درج/كاشير — تغيير نموذج الوردية نفسه
يحتاج قرارًا (انظر تقرير البند M-037).
"""

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import PosSession
from retail.tests_bundle_b import BundleBBase


class PosSessionCloseGuardTests(BundleBBase):
    def _open_session(self):
        resp = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return PosSession.objects.get(pk=resp.data["id"])

    def _close(self, session, user=None, counted="500"):
        if user is not None:
            self.client.force_authenticate(user=user)
        return self.client.post(
            f"/api/retail/pos-sessions/{session.pk}/close/", {"counted_cash": counted}, format="json"
        )

    def _cashier(self):
        """كاشير بصلاحية الترحيل في فرعه وحده — بلا core:branch_all."""
        user = User.objects.create_user(
            username="cashier",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        role = Role.objects.create(company=self.company, code="cashier-close", name_ar="كاشير")
        RolePermission.objects.create(
            role=role, permission=Permission.objects.get(module__code="retail", action="post")
        )
        assign_role(user, role, self.company, self.branch)
        return user

    def test_cashier_cannot_close_a_session_opened_by_someone_else(self):
        session = self._open_session()
        resp = self._close(session, user=self._cashier())
        self.assertEqual(resp.status_code, 403, resp.content)
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.OPEN)
        self.assertIsNone(session.counted_cash)

    def test_opener_closes_his_own_session(self):
        session = self._open_session()
        resp = self._close(session)
        self.assertEqual(resp.status_code, 200, resp.content)
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.CLOSED)

    def test_company_wide_manager_can_close_any_session(self):
        session = self._open_session()
        manager = User.objects.create_user(
            username="branch-manager",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(manager, seed_default_roles(self.company)["admin"], self.company, self.branch)
        resp = self._close(session, user=manager)
        self.assertEqual(resp.status_code, 200, resp.content)
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.CLOSED)
