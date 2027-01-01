"""تاريخ حركة المخزون وتاريخ قيد الاستلام واحد (مراجعة ١٩ ديسمبر).

كان الاستلام يقبل ``movement_date`` لحركة المخزون ويقيّد القيد بتاريخ
الوصول: استلام بتاريخ حركة ٣٠ نوفمبر ووصول ١٠ ديسمبر يضع المخزون في
نوفمبر والقيد في ديسمبر — فرق دائم بين المخزون والدفتر في أي تقرير فترة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, StockMovement
from warehouses.models import Warehouse

from .models import Shipment, ShipmentCost, ShipmentLine
from .services import receive_shipment


class ReceiptDateTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة تواريخ — مراجعة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "foreigntrade")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="dates-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد تواريخ")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تواريخ",
            sku="DATE-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن تواريخ", code="WH-D"
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _shipment(self):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة تواريخ",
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

    def test_journal_date_follows_the_stock_movement_date(self):
        shipment = self._shipment()

        received = receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            movement_date=datetime.date(2026, 11, 30),
        )

        entry = JournalEntry.objects.get(pk=received.journal_entry_id)
        movement = StockMovement.objects.filter(product=self.product).order_by("-id").first()
        self.assertEqual(entry.entry_date, datetime.date(2026, 11, 30))
        self.assertEqual(movement.movement_date, datetime.date(2026, 11, 30))
        self.assertEqual(entry.entry_date, movement.movement_date)

    def test_receipt_without_movement_date_keeps_arrival_date(self):
        shipment = self._shipment()

        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        entry = JournalEntry.objects.get(pk=received.journal_entry_id)
        self.assertEqual(entry.entry_date, datetime.date(2026, 12, 10))
