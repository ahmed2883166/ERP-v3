"""كاش الموديولات المفعّلة: عدد استعلامات ثابت، ويُبطل عند أي تغيير.

فحص الموديول كان يقرأ Module ثم CompanyModule مع كل فحص صلاحية، ومسار
القوائم يفحص صلاحية كل صف — فكان عدد الاستعلامات ينمو مع عدد الصفوف
(٧١ استعلامًا لقائمة مخزون من ٣٠ صفًا مقابل ١٣ لصف واحد). الكاش على
مستوى الطلب، وهذا الملف يثبت أنه لا ينمو ولا يكدب.
"""

import uuid

from django.core.signals import request_started
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.models import Module
from modules.services import activate_activity, activate_core_modules, deactivate_module
from permissions.services import (
    assign_role,
    module_is_active_for_permissions,
    reset_module_cache,
    seed_default_roles,
    user_has_permission,
)


class ModuleCacheTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "medical")
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username=f"cache-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        assign_role(self.user, roles["admin"], self.company, branch)

    def test_repeated_checks_cost_no_queries(self):
        """الفحص الأول يقرأ، وبعده صفر استعلام مهما تكرر فحص الموديول."""
        self.assertTrue(module_is_active_for_permissions(self.company, "medical"))
        with CaptureQueriesContext(connection) as capture:
            for _ in range(20):
                self.assertTrue(module_is_active_for_permissions(self.company, "medical"))
        self.assertEqual(len(capture), 0, [q["sql"] for q in capture])

    def test_deactivation_is_visible_after_the_cache_is_warm(self):
        """تعطيل الموديول يبان في الفحص اللي بعده فورًا، لا بعد انتهاء الطلب."""
        self.assertTrue(user_has_permission(self.user, self.company, "medical", "view"))
        deactivate_module(self.company, "medical")
        self.assertFalse(user_has_permission(self.user, self.company, "medical", "view"))

    def test_module_row_save_invalidates_the_cache(self):
        """تغيير صف Module نفسه (لا CompanyModule) يُبطل الكاش كمان."""
        deactivate_module(self.company, "medical")
        self.assertFalse(module_is_active_for_permissions(self.company, "medical"))
        module = Module.objects.get(code="medical")
        module.is_core = True
        module.save(update_fields=["is_core"])
        # موديول نواة يُفتح دائمًا: لو الكاش مااتصفّرش كان رجع False.
        self.assertTrue(module_is_active_for_permissions(self.company, "medical"))

    def test_request_start_clears_the_cache(self):
        """كل طلب يبدأ بكاش فاضي: قرار تعطيل لا يعيش من طلب إلى طلب."""
        self.assertTrue(module_is_active_for_permissions(self.company, "medical"))
        reset_module_cache()
        with CaptureQueriesContext(connection) as capture:
            self.assertTrue(module_is_active_for_permissions(self.company, "medical"))
        self.assertGreaterEqual(len(capture), 1, "الكاش لم يُصفَّر")

    def test_request_signals_are_wired_to_the_reset(self):
        """المستقبل مربوط بإشارتي بداية الطلب ونهايته (نفس دالة التصفير)."""
        from django.core.signals import request_finished

        for signal in (request_started, request_finished):
            ids = {key[0][0] if isinstance(key[0], tuple) else key[0] for key in signal.receivers}
            expected = (
                "permissions.module_cache_request_started"
                if signal is request_started
                else "permissions.module_cache_request_finished"
            )
            self.assertIn(expected, ids)
