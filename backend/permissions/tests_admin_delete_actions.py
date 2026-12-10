"""لوحة الإدارة: لا حذف جماعي للأدوار ولا لإسناداتها.

delete_selected يمر بـqueryset.delete() فيتجاوز حارس النموذج (Role.delete /
UserRole.delete). حذف دور مسند أو آخر إسناد لمستخدم من اللوحة كان يُسقط
الإسنادات ويعيد المستخدم إلى صلاحيات حقل User.role القديمة — أوسع في حالات
كثيرة — بصمت. الحذف المفرد يمر بحارس النموذج، فيبقى متاحًا.
"""

from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory, TestCase

from core.models import User
from permissions.admin import RoleAdmin, UserRoleAdmin
from permissions.models import Role, UserRole


class AdminBulkDeleteActionTests(TestCase):
    def setUp(self):
        self.site = AdminSite()
        self.request = RequestFactory().get("/admin/permissions/userrole/")
        self.request.user = User.objects.create_user(
            username="admin_staff",
            password="Secret-123-x",
            is_staff=True,
            is_superuser=True,
        )

    def test_user_role_admin_offers_no_bulk_delete(self):
        model_admin = UserRoleAdmin(UserRole, self.site)
        # الأصل يوفّر الإجراء (وإلا كان الفحص بلا معنى)، والحارس يزيله.
        self.assertIn("delete_selected", super(UserRoleAdmin, model_admin).get_actions(self.request))
        self.assertNotIn("delete_selected", model_admin.get_actions(self.request))

    def test_role_admin_offers_no_bulk_delete(self):
        model_admin = RoleAdmin(Role, self.site)
        self.assertIn("delete_selected", super(RoleAdmin, model_admin).get_actions(self.request))
        self.assertNotIn("delete_selected", model_admin.get_actions(self.request))

    def test_single_object_delete_permission_is_kept(self):
        """الحذف المفرد (يمر بحارس النموذج) يبقى متاحًا للمشرف."""
        self.assertTrue(UserRoleAdmin(UserRole, self.site).has_delete_permission(self.request))
        self.assertTrue(RoleAdmin(Role, self.site).has_delete_permission(self.request))
