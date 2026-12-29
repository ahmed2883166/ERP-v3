"""صلاحيات: حذف جرد الأصول مسجَّل في permission_map، والمكتمل لا يُحذف.

DELETE على `/api/assets/counts/{id}/` كان مسارًا مفعّلًا بلا مدخل في الخريطة،
فيرد 403 «ليس لديك صلاحية» لمدير الشركة صاحب كل صلاحياتها — والخريطة وحدها
لا تُمنح. الجرد المكتمل تقرير مسجَّل في التدقيق، فحذفه يُفقد الأثر: يُرفض
برسالة عمل لا برسالة صلاحية.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from assets.models import AssetCount
from assets.services import create_asset_count
from core.models import User
from core.services import create_company_with_setup
from permissions.services import assign_role, seed_default_roles


class AssetCountDeletePermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة أصول")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)
        cls.viewer = User.objects.create_user(
            username="viewer", password="pass1234", role=User.Role.VIEWER, company=cls.company, branch=cls.branch
        )
        assign_role(cls.viewer, cls.roles["viewer"], cls.company, cls.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_admin_deletes_draft_count(self):
        count = create_asset_count(self.company, datetime.date.today())
        resp = self._client(self.admin).delete(f"/api/assets/counts/{count.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(AssetCount.objects.filter(pk=count.pk).exists())

    def test_viewer_without_delete_permission_is_denied(self):
        count = create_asset_count(self.company, datetime.date.today())
        resp = self._client(self.viewer).delete(f"/api/assets/counts/{count.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(AssetCount.objects.filter(pk=count.pk).exists())

    def test_completed_count_is_not_deletable(self):
        count = create_asset_count(self.company, datetime.date.today())
        count.status = AssetCount.Status.COMPLETED
        count.save(update_fields=["status"])
        resp = self._client(self.admin).delete(f"/api/assets/counts/{count.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(AssetCount.objects.filter(pk=count.pk).exists())
