"""مراجعة 15/12/2026 — الدفعة 12 (النقل):

C3  نقل إضافة من بوليصة مسلّمة إلى أخرى يغيّر أرقام المسلّمة بعد قيدها.
C4  صرف تأمين/ادخار صاحب عربية بفرع من جسم الطلب بلا فحص نطاق المستخدم.
C9  مبلغ غير رقمي في عهدة/دفعة مقدمة/بند فاتورة نقل يرد 500 بدل 400.
C10 بوليصة مسلّمة: الالتقاط/التسليم/القطع/الوزن/الحجم/المندوب تُعدّل بعد التسليم.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from permissions.services import assign_role
from treasury.models import TreasuryAccount

from .models import InsuranceRelease, Waybill
from .tests import LogisticsBase


class DeliveredWaybillAdditionTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.delivered = self.waybill(client_price="10000")
        # الإضافة تُنشأ قبل التسليم (بعد التسليم لا تُضاف إضافة أصلًا).
        self.addition = self.add_addition(self.delivered["id"])
        self.deliver(self.delivered["id"])
        self.draft = self.waybill(client_price="10000")

    def test_addition_cannot_move_off_delivered_waybill(self):
        resp = self.client.patch(
            f"/api/logistics/waybill-additions/{self.addition['id']}/",
            {"waybill": self.draft["id"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        from .models import WaybillExtraCharge

        charge = WaybillExtraCharge.objects.get(pk=self.addition["id"])
        self.assertEqual(charge.waybill_id, self.delivered["id"])

    def test_addition_cannot_move_onto_delivered_waybill(self):
        other = self.waybill(client_price="10000")
        other_delivered = self.deliver(other["id"])
        self.assertTrue(other_delivered["status"] == Waybill.Status.DELIVERED)
        resp = self.client.patch(
            f"/api/logistics/waybill-additions/{self.addition['id']}/",
            {"waybill": other["id"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class DeliveredWaybillCargoFreezeTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.wb = self.waybill(client_price="10000")
        self.deliver(self.wb["id"])

    def _patch(self, payload):
        return self.client.patch(f"/api/logistics/waybills/{self.wb['id']}/", payload, format="json")

    def test_weight_frozen_after_delivery(self):
        resp = self._patch({"weight": "9999"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_pieces_frozen_after_delivery(self):
        resp = self._patch({"pieces": "1"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_volume_frozen_after_delivery(self):
        resp = self._patch({"volume": "12.500"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_dates_frozen_after_delivery(self):
        resp = self._patch({"pickup_date": str(self.today - datetime.timedelta(days=5))})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_delegate_frozen_after_delivery(self):
        resp = self._patch({"delegate": None})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_notes_still_editable_after_delivery(self):
        resp = self._patch({"notes": "ملاحظة تشغيلية"})
        self.assertEqual(resp.status_code, 200, resp.content)


class NonNumericAmountTests(LogisticsBase):
    def test_owner_advance_rejects_non_numeric_amount(self):
        resp = self.client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "treasury_account": self.treasury.pk,
                "amount": "ألف",
                "advance_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_driver_custody_rejects_non_numeric_amount(self):
        resp = self.client.post(
            "/api/logistics/driver-custodies/",
            {
                "driver": self.driver["id"],
                "treasury_account": self.treasury.pk,
                "amount": "abc",
                "custody_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class InsuranceReleaseBranchScopeTests(LogisticsBase):
    """صرف التأمين بفرع آخر من جسم الطلب — نفس قاعدة التسوية."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.treasury2 = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch2,
            name="صندوق الفرع الثاني",
            kind="CASH",
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.limited = User.objects.create_user(
            username="limited_insurance",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.limited, cls.roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_insurance_release_rejects_other_branch(self):
        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "branch": self.branch2.pk,
                "treasury_account": self.treasury2.pk,
                "amount": "1000",
                "release_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(InsuranceRelease.objects.filter(owner=self.owner).exists())
