"""بند تكلفة شحنة: مفتاح شحنة شركة أخرى كان يُقبل — حارس على مستوى الطلب.

`ShipmentCostSerializer` كان `ModelSerializer` بلا تضييق شركة، و
`_assert_shipment_branch` بتفحص **الفرع** فقط وترجع فورًا لمستخدم «كل
الفروع». و`ShipmentCost` بلا حقل company (الشحنة هي الحاملة)، فمستخدم
كل الفروع في شركة أ كان يضيف بند تكلفة على شحنة شركة ب فتتغيّر تكلفتها
الواقعة وهو لا يراها.

الاختبار: طلب DRF حقيقي بمستخدم شركة ب ومفتاح شحنة شركة أ ⇒ رفض على
`shipment`، ومفتاح شحنته ⇒ مرور.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.parsers import JSONParser
from rest_framework.request import Request as DRFRequest
from rest_framework.test import APIRequestFactory

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from foreigntrade.models import Shipment
from foreigntrade.serializers import ShipmentCostSerializer
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


def _company(username):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "foreigntrade")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _request(user, data):
    # ?branch=all: مستخدم صاحب كل الفروع، فيمرّ حارس الفرع في المسلسل
    # (`_assert_shipment_branch`) ولا يبقى أمام المفتاح إلا تضييق الشركة.
    raw = APIRequestFactory().post("/api/foreigntrade/costs/?branch=all", data, format="json")
    raw.user = user
    request = DRFRequest(raw, parsers=[JSONParser()])
    request._user = user
    return request


class ShipmentCostCompanyGuardTests(TestCase):
    def setUp(self):
        self.company_a, self.branch_a, self.user_a = _company("ft-a")
        self.company_b, self.branch_b, self.user_b = _company("ft-b")
        self.shipment_a = Shipment.objects.create(
            company=self.company_a,
            branch=self.branch_a,
            direction=Shipment.Direction.IMPORT,
            shipping_date=datetime.date(2026, 1, 10),
        )
        self.shipment_b = Shipment.objects.create(
            company=self.company_b,
            branch=self.branch_b,
            direction=Shipment.Direction.IMPORT,
            shipping_date=datetime.date(2026, 1, 11),
        )

    def _serializer(self, user, shipment, **extra):
        data = {"shipment": shipment.pk, "kind": "FREIGHT", "amount": "1000.00", **extra}
        return ShipmentCostSerializer(data=data, context={"request": _request(user, data)})

    def test_shipment_of_another_company_is_rejected(self):
        serializer = self._serializer(self.user_b, self.shipment_a)

        self.assertFalse(serializer.is_valid())
        self.assertIn("shipment", serializer.errors)

    def test_own_shipment_passes(self):
        serializer = self._serializer(self.user_b, self.shipment_b)

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_unknown_extra_field_does_not_break_the_screen(self):
        """جسم الشاشة قد يحمل حقولًا زائدة — التضييق لا يرفضها."""
        serializer = self._serializer(self.user_b, self.shipment_b, screen_only_field="x")

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_no_cost_row_is_created_for_the_other_company(self):
        serializer = self._serializer(self.user_b, self.shipment_a)
        serializer.is_valid()

        from foreigntrade.models import ShipmentCost

        self.assertFalse(ShipmentCost.objects.filter(shipment=self.shipment_a).exists())
        self.assertFalse(ShipmentCost.objects.filter(shipment=self.shipment_b).exists())
        self.assertEqual(Decimal(self.shipment_a.costs.count()), Decimal("0"))
