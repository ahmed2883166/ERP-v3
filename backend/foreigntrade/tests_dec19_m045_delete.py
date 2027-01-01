"""M-045: حذف بند أو تكلفة شحنة مستلمة بـDELETE يخالف المستند الدفتر.

``ShipmentLineSerializer.validate`` و``ShipmentCostSerializer.validate``
يمنعان تعديل مستلمة، لكن الحذف لا يمرّ على ``validate`` في DRF — فطلب
DELETE واحد كان يمحو بندًا أو تكلفة من المستند بعد ترحيل قيمتها إلى
المخزون و2120، ويترك الدفتر بلا مستند يفسّر الفرق.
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
from retail.models import Product

from .models import Shipment, ShipmentCost, ShipmentLine
from .services import receive_shipment


class ReceivedShipmentDeleteTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة حذف بنود — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="delete-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد حذف")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف حذف",
            sku="DEL-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة حذف",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        self.line = ShipmentLine.objects.create(
            shipment=self.shipment,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("10"),
        )
        self.cost = ShipmentCost.objects.create(
            shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000")
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _receive(self):
        return receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)

    def test_line_of_received_shipment_cannot_be_deleted(self):
        self._receive()

        response = self.client.delete(f"/api/foreigntrade/shipment-lines/{self.line.pk}/")

        self.assertEqual(response.status_code, 400)
        self.assertTrue(ShipmentLine.objects.filter(pk=self.line.pk).exists())

    def test_cost_of_received_shipment_cannot_be_deleted(self):
        self._receive()

        response = self.client.delete(f"/api/foreigntrade/shipment-costs/{self.cost.pk}/")

        self.assertEqual(response.status_code, 400)
        self.assertTrue(ShipmentCost.objects.filter(pk=self.cost.pk).exists())

    def test_line_of_shipped_shipment_cannot_be_deleted(self):
        self.shipment.status = Shipment.Status.IN_TRANSIT
        self.shipment.save(update_fields=["status"])

        response = self.client.delete(f"/api/foreigntrade/shipment-lines/{self.line.pk}/")

        self.assertEqual(response.status_code, 400)
        self.assertTrue(ShipmentLine.objects.filter(pk=self.line.pk).exists())

    def test_line_of_draft_shipment_is_deleted(self):
        """المسودة تبقى قابلة للتصحيح — الحارس على المستند المرحّل لا على كل شحنة."""
        draft = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="مسودة",
            exchange_rate=Decimal("50"),
            status=Shipment.Status.DRAFT,
        )
        line = ShipmentLine.objects.create(
            shipment=draft, product=self.product, quantity=Decimal("5"), unit_price=Decimal("10")
        )

        response = self.client.delete(f"/api/foreigntrade/shipment-lines/{line.pk}/")

        self.assertEqual(response.status_code, 204)
        self.assertFalse(ShipmentLine.objects.filter(pk=line.pk).exists())
