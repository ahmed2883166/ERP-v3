"""FT-FT7: بنود التكلفة (شحن/جمارك) تُدخل أثناء الشحن لا في المسودة فقط.

قبل الإصلاح: `ShipmentCostSerializer` يرفض أي تعديل بعد خروج الشحنة من
المسودة، وفواتير الشحن والجمارك تصل عادةً والشحنة في الطريق — فلا سبيل
لإدخالها قبل الاستلام.
بعد الإصلاح: التكلفة تُعدّل حتى الاستلام (حيث تُثبَّت في التكلفة الواقعة)،
والشحنة الملغاة/المقفولة ترفض التعديل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from warehouses.models import Warehouse

from .models import Shipment, ShipmentCost


class CostLinesBeforeReceiptTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة تكاليف — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="cost-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد تكاليف")
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن تكاليف", code="WH-C"
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _shipment(self, status):
        return Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة تكاليف",
            shipping_date=datetime.date(2026, 11, 20),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            warehouse=self.warehouse,
            status=status,
        )

    def test_cost_can_be_added_while_in_transit(self):
        shipment = self._shipment(Shipment.Status.IN_TRANSIT)
        resp = self.client.post(
            "/api/foreigntrade/shipment-costs/",
            {"shipment": shipment.pk, "kind": ShipmentCost.Kind.FREIGHT, "amount": "1500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(ShipmentCost.objects.filter(shipment=shipment).count(), 1)

    def test_cancelled_shipment_rejects_cost_edits(self):
        shipment = self._shipment(Shipment.Status.CANCELLED)
        resp = self.client.post(
            "/api/foreigntrade/shipment-costs/",
            {"shipment": shipment.pk, "kind": ShipmentCost.Kind.FREIGHT, "amount": "1500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
