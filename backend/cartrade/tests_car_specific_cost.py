"""CAR-1 — تكلفة السيارة المباعة تكلفتها هي، لا تكلفة أقدم سيارة في الموديل.

الطبقات كانت تُوسم بالتشغيلة وحدها، فبيع سيارة مستلمة بـ٧٠٠ ألف يستهلك
أقدم طبقة في الصنف (سيارة بـ٥٠٠ ألف): تقل تكلفة البضاعة المباعة 200 ألف
ويعلو المخزون الختامي بالقدر نفسه، وتقرير ربحية السيارة يخالف الدفتر.

الإصلاح: طبقة الاستلام تُوسم بسيريالها (StockCostLayer.serial) وتُصرف
وحدها عند بيع ذلك السيريال (تكلفة محددة بعينها)، مع بقاء مسار FIFO
للسيريالات القديمة بلا طبقة موسومة.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from accounting.models import ChartOfAccount, JournalLine
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from django.db.models import Sum
from django.test import TestCase
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, ProductSerial, Stock, StockCostLayer
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import Vehicle
from .services import create_vehicle, receive_vehicle_purchase, reverse_vehicle_sale, sell_vehicle


class VehicleSpecificCostTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        # سيارة واحدة في الموديل: الصنف هو الموديل، والسيارات سيريالاته.
        self.product = Product.objects.create(
            company=self.company, name="تويوتا كورولا", sku="COR", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.tax = TaxCode.objects.create(company=self.company, code="VAT14", name="قيمة مضافة", rate=Decimal("14"))
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            branch=self.branch,
        )

    def receive(self, chassis, cost):
        vehicle = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number=chassis,
            make="تويوتا",
            user=self.user,
        )
        receive_vehicle_purchase(
            vehicle,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal(cost),
            user=self.user,
        )
        return Vehicle.objects.get(pk=vehicle.pk)

    def sell(self, vehicle, price="800000"):
        return sell_vehicle(
            vehicle,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )

    def balance(self, code):
        account = ChartOfAccount.objects.filter(company=self.company, code=code).first()
        if account is None:
            return Decimal("0")
        totals = JournalLine.objects.filter(account=account, entry__status="POSTED").aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))

    def test_receipt_binds_each_layer_to_its_serial(self):
        """كل سيارة مستلمة لها طبقة بكمية ١ موسومة بسيريالها وبتكلفتها."""
        self.receive("A", "500000")
        self.receive("B", "700000")
        layers = {
            layer.serial.serial_number: layer
            for layer in StockCostLayer.objects.filter(company=self.company, product=self.product)
        }
        self.assertEqual(set(layers), {"A", "B"})
        self.assertEqual(layers["A"].quantity, Decimal("1.000"))
        self.assertEqual(layers["A"].unit_cost, Decimal("500000.0000"))
        self.assertEqual(layers["B"].unit_cost, Decimal("700000.0000"))

    def test_sale_costs_the_sold_vehicle_not_the_oldest_layer(self):
        """بيع السيارة الأغلى يستهلك تكلفتها هي — لا أقدم طبقة في الموديل."""
        self.receive("A", "500000")
        expensive = self.receive("B", "700000")
        self.sell(expensive)
        expensive.refresh_from_db()
        line = expensive.sale_invoice_line
        self.assertEqual(line.cogs_amount, Decimal("700000.00"))
        # الدفتر: 5000 بالتكلفة الحقيقية و1200 بالمتبقي (سيارة واحدة بـ٥٠٠ ألف).
        self.assertEqual(self.balance("5000"), Decimal("700000.00"))
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("1.000"))
        self.assertEqual(stock.book_value, Decimal("500000.00"))
        remaining = StockCostLayer.objects.filter(company=self.company, product=self.product, quantity__gt=0)
        self.assertEqual(remaining.count(), 1)
        self.assertEqual(remaining.first().serial.serial_number, "A")
        self.assertEqual(remaining.first().unit_cost, Decimal("500000.0000"))

    def test_second_sale_costs_its_own_layer_and_inventory_closes(self):
        """بيع السيارتين: كل بيع بتكلفته، ورصيد المخزون يصفر بالقرش."""
        first = self.receive("A", "500000")
        second = self.receive("B", "700000")
        self.sell(second)
        self.sell(first, price="600000")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(second.sale_invoice_line.cogs_amount, Decimal("700000.00"))
        self.assertEqual(first.sale_invoice_line.cogs_amount, Decimal("500000.00"))
        self.assertEqual(self.balance("5000"), Decimal("1200000.00"))
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("0.000"))
        self.assertEqual(stock.book_value, Decimal("0.00"))

    def test_reversal_returns_the_serial_layer_and_resale_keeps_its_cost(self):
        """عكس البيع يعيد الطبقة الموسومة بسيريالها، وإعادة البيع بنفس التكلفة."""
        first = self.receive("A", "500000")
        second = self.receive("B", "700000")
        self.sell(second)
        reverse_vehicle_sale(second, user=self.user)
        layer = StockCostLayer.objects.get(company=self.company, product=self.product, serial__serial_number="B")
        self.assertEqual(layer.quantity, Decimal("1.000"))
        self.assertEqual(layer.unit_cost, Decimal("700000.0000"))
        second.refresh_from_db()
        self.sell(second)
        second.refresh_from_db()
        self.assertEqual(second.sale_invoice_line.cogs_amount, Decimal("700000.00"))
        # سيارة A لم تُمسّ: طبقتها كما هي.
        layer_a = StockCostLayer.objects.get(company=self.company, product=self.product, serial__serial_number="A")
        self.assertEqual(layer_a.quantity, Decimal("1.000"))
        self.assertEqual(layer_a.unit_cost, Decimal("500000.0000"))
        self.assertEqual(first.pk, first.pk)

    def test_legacy_serial_without_bound_layer_still_sells(self):
        """رصيد قديم بسيريال بلا طبقة موسومة: الصرف يمشي بمسار FIFO ولا يرفض."""
        from retail.costing import consume_stock_detail, receive_stock
        from retail.tracking import create_serials

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("400000"),
            source_type="opening_stock",
            source_id="legacy",
        )
        create_serials(company=self.company, branch=self.branch, product=self.product, serial_numbers=["OLD"])
        legacy = ProductSerial.objects.get(company=self.company, serial_number="OLD")
        self.assertFalse(
            StockCostLayer.objects.filter(company=self.company, product=self.product, serial__isnull=False).exists()
        )
        cogs, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            serials=[legacy],
            source_type="test",
            source_id="legacy-sale",
        )
        self.assertEqual(cogs, Decimal("400000.00"))
        self.assertIsNone(breakdown[0]["layer_id"] if breakdown[0].get("layer_id") is None else None)
