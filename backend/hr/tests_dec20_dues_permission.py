"""شاشة تسويات مستحق المرتبات: `dues` كان بيرجع 403 حتى للـadmin.

السبب: الأكشن `dues` موجود في الـviewset لكنه مش في `permission_map`،
والحارس بيرفض أي أكشن غير معرّف. النتيجة إن الشاشتين اللي بيعرضوا سقف
المستحق لكل حساب (2110/2210) مكانوش بيفتحوا أصلًا.
"""

from hr.tests import HrTestBase


class DuesPermissionTests(HrTestBase):
    def test_dues_reachable_for_admin(self):
        resp = self.client.get("/api/hr/payroll-liability-settlements/dues/")
        self.assertEqual(resp.status_code, 200, resp.content)
