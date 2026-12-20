"""رفع حد الخصم يحتاج معتمِدًا آخر — والتضييق يسري فورًا (M-032).

الثغرة: موظف واحد يرفع حد الخصم، يمرّر خصم ٩٠٪، ثم يعيد الحد — خطوتان
مسجّلتان تدقيقيًا وغير ممنوعتين. الحل: التوسيع يُحفظ طلبًا معلّقًا حتى
يعتمده مستخدم آخر، والحدود السارية تبقى كما هي حتى ذلك الحين.
"""

import uuid
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

POLICY_URL = "/api/approvals/policy/"


class DiscountPolicyApprovalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        # محرر بصلاحية تعديل السياسة وحدها: من يملك الاعتماد لا يطلب توسيعًا
        # (وإلا صار بإمكانه اعتماد زيادته بتبديل الطالب).
        policy_role = Role.objects.create(
            company=self.company, code=f"policy-{uuid.uuid4().hex[:6]}", name_ar="محرر سياسة"
        )
        for code in ("approvals:view", "approvals:edit"):
            RolePermission.objects.create(
                role=policy_role,
                permission=Permission.objects.get(module__code="approvals", action=code.split(":")[1]),
            )
        self.editor = User.objects.create_user(
            username=f"editor-{uuid.uuid4().hex[:8]}",
            password="x",
            company=self.company,
            branch=self.branch,
        )
        # سياسة الخصم على مستوى الشركة كلها: تعديلها يشترط دورًا عامًا
        # (بلا فرع)، والمستخدم نفسه يبقى على فرعه.
        assign_role(self.editor, policy_role, self.company, None)
        self.approver = User.objects.create_user(
            username=f"approver-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.editor)

    def _put(self, payload, user=None):
        if user is not None:
            self.client.force_authenticate(user=user)
        return self.client.put(POLICY_URL, payload, format="json")

    def _approve(self, user):
        self.client.force_authenticate(user=user)
        return self.client.post(POLICY_URL, {}, format="json")

    def _policy(self):
        from approvals.models import DiscountApprovalPolicy

        return DiscountApprovalPolicy.objects.get(company=self.company)

    def _set_limit(self, value):
        response = self._put({"sales_max_discount_pct": value})
        self.assertIn(response.status_code, (200, 202), response.content)
        return response

    def test_raising_the_limit_does_not_apply_before_approval(self):
        self._set_limit("10.00")

        raised = self._set_limit("90.00")

        self.assertEqual(raised.status_code, 202, raised.content)
        self.assertTrue(raised.data["pending_approval"])
        # الحد الساري لسه ١٠٪ — ده جوهر الإصلاح: لو اتغيّر، الثغرة رجعت.
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("10.00"))
        self.assertEqual(self._policy().pending_changes, {"sales_max_discount_pct": "90.00"})

    def test_another_user_approves_and_the_limit_applies(self):
        self._set_limit("10.00")
        self._set_limit("90.00")

        approved = self._approve(self.approver)

        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("90.00"))
        self.assertEqual(self._policy().pending_changes, {})

    def test_the_requester_cannot_approve_his_own_raise(self):
        # مسار الواجهة صار يمنع صاحب approvals:approve من الطلب أصلًا، فالحارس
        # يبقى طبقة ثانية: طلب باسم معتمِد لا يعتمده هو.
        self._set_limit("10.00")
        self._set_limit("90.00")
        policy = self._policy()
        policy.pending_requested_by = self.approver
        policy.save(update_fields=["pending_requested_by"])

        response = self._approve(self.approver)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("معتمِدًا آخر", str(response.data))
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("10.00"))

    def test_lowering_the_limit_applies_immediately(self):
        self._set_limit("90.00")
        # أول ضبط: لا حد سابق ⇒ تضييق يسري فورًا.
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("90.00"))

        response = self._put({"sales_max_discount_pct": "20.00"})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("20.00"))
        self.assertEqual(self._policy().pending_changes, {})

    def test_disabling_the_policy_is_a_pending_raise(self):
        self._set_limit("10.00")

        response = self._put({"is_active": False})

        self.assertEqual(response.status_code, 202, response.content)
        self.assertTrue(self._policy().is_active, "تعطيل السياسة توسيع — لا يسري بيد واحدة")

    def test_message_names_the_remedy_when_no_other_approver_exists(self):
        # شركة صغيرة: الطالب هو الوحيد بصلاحية الاعتماد ⇒ الرسالة تقول الحل
        # بالحرف، ولا اعتماد ذاتي بعد مهلة.
        User.objects.filter(pk=self.approver.pk).update(is_active=False)
        self._set_limit("10.00")

        response = self._put({"sales_max_discount_pct": "90.00"})

        self.assertEqual(response.status_code, 202, response.content)
        self.assertFalse(response.data["other_approver_exists"])
        self.assertIn("اعمل واحد من شاشة المستخدمين", response.data["detail"])

    # ------------------------------------------------ ثغرتا الاعتماد (مراجعة)
    def _editor_only_user(self, username):
        """مستخدم بصلاحية تعديل السياسة وحدها (بلا اعتماد)."""
        from permissions.models import Permission, Role, RolePermission

        role = Role.objects.create(company=self.company, code=f"policy-{uuid.uuid4().hex[:6]}", name_ar="محرر سياسة")
        for code in ("approvals:view", "approvals:edit"):
            permission = Permission.objects.get(module__code="approvals", action=code.split(":")[1])
            RolePermission.objects.create(role=role, permission=permission)
        user = User.objects.create_user(username=username, password="x", company=self.company, branch=self.branch)
        assign_role(user, role, self.company, None)
        return user

    def test_an_approver_cannot_request_a_raise(self):
        # من يملك الاعتماد لا يطلب توسيعًا: وإلا رفع ثم رفع غيره فصار الطلب
        # باسم الثاني، فيعتمده الأول — اعتماد ذاتي بتبديل الطالب.
        self._set_limit("10.00")

        response = self._put({"sales_max_discount_pct": "90.00"}, user=self.approver)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("10.00"))
        self.assertEqual(self._policy().pending_changes, {})

    def test_a_second_user_cannot_take_over_a_pending_request(self):
        editor2 = self._editor_only_user("editor2")
        self._set_limit("10.00")
        self.assertEqual(self._put({"sales_max_discount_pct": "90.00"}).status_code, 202)
        self.assertEqual(self._policy().pending_requested_by_id, self.editor.pk)

        takeover = self._put({"sales_max_discount_pct": "95.00"}, user=editor2)

        # الطلب يفضل باسم الأول ولا يتغيّر رقمه.
        self.assertEqual(takeover.status_code, 400, takeover.content)
        self.assertEqual(self._policy().pending_requested_by_id, self.editor.pk)
        self.assertEqual(self._policy().pending_changes, {"sales_max_discount_pct": "90.00"})
        # والأول لا يعتمده لنفسه.
        self.assertEqual(self._approve(self.editor).status_code, 403)

    def test_a_later_tightening_cancels_the_pending_raise(self):
        # رفع ٢٠٪ معلّق ثم خفض ٥٪ يسري فورًا: الاعتماد بعدها لا يجوز أن يعيد
        # الرفع ويبخّر الخفض.
        self._set_limit("10.00")
        self.assertEqual(self._put({"sales_max_discount_pct": "20.00"}).status_code, 202)
        self.assertEqual(self._policy().pending_changes, {"sales_max_discount_pct": "20.00"})

        tightened = self._put({"sales_max_discount_pct": "5.00"})

        self.assertEqual(tightened.status_code, 200, tightened.content)
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("5.00"))
        self.assertEqual(self._policy().pending_changes, {})

        approved = self._approve(self.approver)

        # مفيش شيء معلّق بعد التضييق، فالاعتماد يردّ 400 بوضوح ولا يعيد الرفع.
        self.assertEqual(approved.status_code, 400, approved.content)
        self.assertIn("لا يوجد تغيير معلّق", str(approved.data))
        self.assertEqual(self._policy().sales_max_discount_pct, Decimal("5.00"))
        self.assertEqual(self._policy().pending_changes, {})
