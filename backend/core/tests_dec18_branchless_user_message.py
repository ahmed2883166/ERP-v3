"""L-013: القفل الصامت لمستخدم بلا فرع.

حالة الكود قبل الإصلاح:
- الحارس المركزي في `branch_from_request` يرفع رسالة صريحة لمستخدم بلا
  فرع (٣ مواضع)، فالغالب الأكبر من الشاشات كان واضيحًا أصلًا.
- لكن `BranchScopedMixin.apply_branch_filter` كان لا يزال يُرجع
  `qs.none()` في نفس الحالة: أي مسار يصل إليه بلا المرور بالحارس
  المركزي كان يعطي «مفيش بيانات» صامتة بدل رسالة.
- قاعدة «الصفوف بلا فرع تظهر في كل الفروع» سلوك **مقصود وموثّق**
  (`branch_scope_q`) — لم تُلمس هنا.

الإصلاح: نفس الرفض الصريح (403) بنفس صياغة الحارس المركزي، فلا يبقى
مسار يعطي نتيجة فاضية صامتة. قاعدة «الصفوف بلا فرع تظهر في كل الفروع»
لم تُلمس، والاستثناء المقصود (موظف HR بلا فرع) يمرّ من مساره.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.tests import make_company

USERS_URL = "/api/core/users/"


class BranchlessUserMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        viewer_role = Role.objects.create(company=cls.company, code="users_viewer", name_ar="قارئ مستخدمين")
        RolePermission.objects.create(
            role=viewer_role, permission=Permission.objects.get(module__code="core", action="view")
        )
        cls.branchless = User.objects.create_user(
            username="no-branch", password="pass12345", role=User.Role.VIEWER, company=cls.company, branch=None
        )
        assign_role(cls.branchless, viewer_role, cls.company, None)
        # دور يملك إدارة المستخدمين: قرار ٢/١ حصر القائمة في المدير وإدارة
        # المستخدمين، فالغرض هنا فحص نطاق الفرع — والمستخدم يجب أن يعدّي
        # طبقة الصلاحية أولًا ليكون الفحص عن النطاق لا عن المنع.
        manage_role = Role.objects.create(company=cls.company, code="users_manager", name_ar="إدارة المستخدمين")
        for action in ("view", "manage"):
            RolePermission.objects.create(
                role=manage_role, permission=Permission.objects.get(module__code="core", action=action)
            )
        cls.branch_user = User.objects.create_user(
            username="with-branch",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.branch_user, manage_role, cls.company, cls.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_branchless_user_gets_an_explicit_message_not_an_empty_list(self):
        """مستخدم بلا فرع: 403 برسالة مفهومة بدل 200 بقائمة فاضية."""
        resp = self._client(self.branchless).get(USERS_URL)

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مرتبط بفرع", str(resp.data))

    def test_branch_user_still_lists(self):
        resp = self._client(self.branch_user).get(USERS_URL)

        self.assertEqual(resp.status_code, 200, resp.content)

    def test_company_manager_still_lists(self):
        """صلاحية «كل الفروع» لا تتأثر — النطاق الكامل كما كان."""
        resp = self._client(self.admin).get(USERS_URL)

        self.assertEqual(resp.status_code, 200, resp.content)
