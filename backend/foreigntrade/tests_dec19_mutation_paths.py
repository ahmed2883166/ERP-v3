"""مسارات تعديل بتعدّي حراس الشحنة المستلمة (مراجعة ١٩ ديسمبر).

الشحنة المستلمة مستند مُثبت: تكلفتها الواقعة رحّلت إلى المخزون والقيود،
ومخزنها هو مخزن صرف فواتير البيع. ثلاثة مسارات كانت تعدّل المستند بعد
الاستلام بلا عكس: إعادة توزيع التكلفة، وتغيير المخزن، وتغيير طريقة التوزيع.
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
from warehouses.models import Warehouse

from .models import Shipment, ShipmentCost, ShipmentLine
from .services import allocate_costs, receive_shipment


class ReceivedShipmentMutationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة مسارات — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="paths-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد مسارات")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مسارات",
            sku="PATH-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, name="مخزن أ", code="WH-A")
        self.other_warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن ب", code="WH-B"
        )
        self.shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة مسارات",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            warehouse=self.warehouse,
            status=Shipment.Status.ARRIVED,
        )
        self.line = ShipmentLine.objects.create(
            shipment=self.shipment,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("10"),
        )
        ShipmentCost.objects.create(shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.shipment.refresh_from_db()
        self.line.refresh_from_db()
        self.unit_cost = self.line.landed_unit_cost  # ١٠ × ٥٠ + ١٠٠٠/١٠٠ = ٥١٠

    def test_allocate_after_receipt_is_refused_and_cost_unchanged(self):
        self.assertEqual(self.unit_cost, Decimal("510.0000"))

        response = self.client.post(f"/api/foreigntrade/shipments/{self.shipment.pk}/allocate/", {}, format="json")

        self.assertEqual(response.status_code, 400)
        self.line.refresh_from_db()
        self.assertEqual(self.line.landed_unit_cost, self.unit_cost)

    def test_warehouse_change_after_receipt_is_refused(self):
        response = self.client.patch(
            f"/api/foreigntrade/shipments/{self.shipment.pk}/",
            {"warehouse": self.other_warehouse.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.warehouse_id, self.warehouse.pk)

    def test_allocation_method_change_after_receipt_is_refused(self):
        response = self.client.patch(
            f"/api/foreigntrade/shipments/{self.shipment.pk}/",
            {"allocation_method": Shipment.AllocationMethod.QUANTITY},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.allocation_method, Shipment.AllocationMethod.VALUE)

    def test_allocate_before_receipt_still_works(self):
        """التوزيع قبل الاستلام معاينة مشروعة — الحارس على المستند المرحّل فقط."""
        draft = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="مسودة توزيع",
            exchange_rate=Decimal("50"),
            warehouse=self.warehouse,
            status=Shipment.Status.DRAFT,
        )
        ShipmentLine.objects.create(
            shipment=draft, product=self.product, quantity=Decimal("10"), unit_price=Decimal("10")
        )
        ShipmentCost.objects.create(shipment=draft, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("500"))

        response = self.client.post(f"/api/foreigntrade/shipments/{draft.pk}/allocate/", {}, format="json")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Decimal(str(response.json()["landed_total"])), Decimal("5500.00"))
        self.assertEqual(allocate_costs(draft)["lines"], 1)
