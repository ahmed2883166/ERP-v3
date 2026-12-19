"""L-014 — لوحة Django admin للمشرف العام وحده.

مدير الشركة يُنشأ بـ``is_staff=True`` (وصلاحية ``core:manage`` تعني أن كل
مدير شركة staff)، فكان يفتح لوحة Django الإدارية: لا ترشيح شركة في أي
ModelAdmin، فمنح صلاحية نموذج واحد يفتح صفوف كل الشركات، وصفحات اللوحة لا
تمر بصلاحيات المشروع ولا بترويسة الفرع. شاشات البرنامج بديل كامل، فالحارس
على اللوحة نفسها: المشرف العام وحده — ويرثه أي تسجيل جديد بلا تعديل.

جزء MFA من البند ليس هنا: إلزام جهاز المصادقة للمشرف العام وحده قرار
موثّق (core/mfa.py::enrollment_required) — انظر تقرير البند.
"""

from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase

from core.models import User
from retail.tests import make_company


class DjangoAdminScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin_user = make_company()
        cls.superuser = User.objects.create_superuser(username="root", password="pass1234")

    def _has_permission(self, user):
        request = RequestFactory().get("/admin/")
        request.user = user
        return admin.site.has_permission(request)

    def test_company_admin_is_staff_but_cannot_open_the_admin(self):
        # مدير الشركة staff (كما يُنشأ فعلًا) — ولوحة الإدارة مغلقة عليه.
        self.admin_user.is_staff = True
        self.admin_user.save(update_fields=["is_staff"])
        self.assertFalse(self._has_permission(self.admin_user))

    def test_superuser_keeps_access(self):
        self.assertTrue(self._has_permission(self.superuser))

    def test_anonymous_and_inactive_are_refused(self):
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        self.assertFalse(admin.site.has_permission(request))
        inactive = User.objects.create_superuser(username="root-off", password="pass1234", is_active=False)
        self.assertFalse(self._has_permission(inactive))
