"""مستند تسوية خصم المنبع: لا تعديل، والرد 405 لا 403.

المستند لقطة فترة صادرة (لا تُعاد حسابها)، وواجهته لم تكن تعرّف تحديثًا ولا
تسجّله في permission_map، فكان PUT/PATCH يردّ 403 «ليس لديك صلاحية» لأي مدير
شركة — رسالة صلاحية على إجراء غير موجود أصلًا. الصواب 405. الحذف والإجراءات
الأخرى تبقى كما هي.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from permissions.services import assign_role, seed_default_roles
from tax.models import WhtSettlement


class WhtSettlementNoEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة خصم منبع")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)
        cls.today = datetime.date.today()

    def _client(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        return client

    def _settlement(self):
        # مستند فارغ يُنشأ مباشرة: الاختبار لإجراءات HTTP على المستند لا لحساب
        # لقطة الخصم (تلك مغطاة في tests_dec18_wht_settlement).
        settlement = WhtSettlement.objects.create(
            company=self.company,
            period_key=f"{self.today:%Y-%m}",
            period_start=self.today.replace(day=1),
            period_end=self.today,
            notes="تسوية الفترة",
        )
        return settlement.pk

    def test_put_and_patch_are_not_allowed(self):
        settlement_id = self._settlement()
        for method in ("put", "patch"):
            resp = getattr(self._client(), method)(
                f"/api/tax/wht-settlements/{settlement_id}/",
                {"notes": "تعديل"},
                format="json",
            )
            self.assertEqual(resp.status_code, 405, f"{method}: {resp.status_code} {resp.content}")

    def test_draft_settlement_still_deletable(self):
        settlement_id = self._settlement()
        resp = self._client().delete(f"/api/tax/wht-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(WhtSettlement.objects.filter(pk=settlement_id).exists())
