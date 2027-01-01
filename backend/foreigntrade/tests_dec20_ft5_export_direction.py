"""FT-FT5: شحنة تصدير لا تُستلم ولا تُسدد بمسار الاستيراد.

قبل الإصلاح: `receive_shipment` و`settle_foreign_supplier` لا يقرآن
`shipment.direction` إطلاقًا، فشحنة EXPORT تُستلم في المخزون بتكلفة واقعة
وتفتح ذمة مورّد أجنبي وتُسدد — أرقام مخزون وذمم لا تخص التصدير.
بعد الإصلاح: المسار يرفض شحنة التصدير برسالة صريحة، والاستيراد كما هو.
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
from .services import receive_shipment


class ExportShipmentDirectionTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة اتجاه — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="dir-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد اتجاه")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف اتجاه",
            sku="DIR-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن اتجاه", code="WH-DIR"
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _shipment(self, direction):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            direction=direction,
            reference="شحنة اتجاه",
            shipping_date=datetime.date(2026, 11, 20),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            warehouse=self.warehouse,
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=shipment, product=self.product, quantity=Decimal("100"), unit_price=Decimal("10")
        )
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000"))
        return shipment

    def test_export_shipment_is_not_received_as_import(self):
        shipment = self._shipment(Shipment.Direction.EXPORT)
        with self.assertRaisesMessage(ValueError, "شحنة تصدير"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        shipment.refresh_from_db()
        self.assertIsNone(shipment.received_at)

    def test_import_shipment_still_receives(self):
        shipment = self._shipment(Shipment.Direction.IMPORT)
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertIsNotNone(received.received_at)
