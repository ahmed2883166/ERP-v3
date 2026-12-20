"""تعطيل موديول يغلق بياناته لا قائمته فقط (M-030).

المرفقات والتقارير والدفتر والتدقيق كانت تستدعي فحص الصلاحية مباشرة،
فتمرّ بعد تعطيل الموديول وتقرأ بياناته. الفحص هنا هو البوابة نفسها.
"""

import uuid

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules, deactivate_module
from permissions.services import (
    assign_role,
    seed_default_roles,
    user_has_permission,
)


class ModuleGateTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        # موديول طرفي بلا موديولات تعتمد عليه — تعطيل retail مرفوض لأن
        # purchasing وprice_lists يعتمدان عليه، والفحص هنا عن بوابة التعطيل.
        activate_activity(self.company, "medical")
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username=f"admin-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        assign_role(self.user, roles["admin"], self.company, branch)

    def test_disabled_module_revokes_its_permissions(self):
        self.assertTrue(user_has_permission(self.user, self.company, "medical", "view"))

        deactivate_module(self.company, "medical")

        # الصلاحية مسندة للمستخدم، لكن الموديول معطّل: البيانات تُغلق.
        self.assertFalse(user_has_permission(self.user, self.company, "medical", "view"))
        self.assertFalse(user_has_permission(self.user, self.company, "medical", "create"))

    def test_core_module_stays_open_when_another_module_is_disabled(self):
        deactivate_module(self.company, "medical")

        # تعطيل موديول لا يمسّ غيره: المحاسبة تبقى مفتوحة.
        self.assertTrue(user_has_permission(self.user, self.company, "accounting", "view"))

    def test_reactivation_restores_access(self):
        deactivate_module(self.company, "medical")
        self.assertFalse(user_has_permission(self.user, self.company, "medical", "view"))

        activate_activity(self.company, "medical")

        self.assertTrue(user_has_permission(self.user, self.company, "medical", "view"))
