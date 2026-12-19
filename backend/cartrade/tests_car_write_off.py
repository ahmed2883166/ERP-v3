"""CAR-4 — شطب السيارة التالفة: خروج من المخزون بقيد خسارة، لا بقاء بلا شطب.

قبل الإصلاح لم يكن للسيارة التالفة مسار: التسوية الكمية ترفض الأصناف
المتتبعة بالسيريال، وحالات `Vehicle` بلا «تالفة». فيبقى السيريال AVAILABLE
في الكمية والقيمة الدفترية وتقييم المخزون، ولا يُسجَّل مصروف تلف.

الإصلاح: `write_off_damaged_vehicle` تصرف طبقة السيريال نفسه بحركة DAMAGE،
وتُرحّل مدين 5200 / دائن 1200 بقيمته، وتوسم السيريال والعربية DAMAGED.
"""

import datetime
from decimal import Decimal

from accounting.models import ChartOfAccount, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from django.db.models import Sum
from django.test import TestCase
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, ProductSerial, Stock, StockCostLayer, StockMovement
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import Vehicle
from .services import (
    create_vehicle,
    receive_vehicle_purchase,
    reserve_vehicle,
    sell_vehicle,
    write_off_damaged_vehicle,
)


class VehicleWriteOffTests(TestCase):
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

    def balance(self, code):
        account = ChartOfAccount.objects.filter(company=self.company, code=code).first()
        if account is None:
            return Decimal("0")
        totals = JournalLine.objects.filter(account=account, entry__status="POSTED").aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))

    def test_write_off_removes_stock_and_posts_loss(self):
        """الشطب: الكمية تنقص، خسارة 5200 بقيمة السيارة، 1200 ينقص بنفس القيمة."""
        damaged = self.receive("D1", "600000")
        keep = self.receive("D2", "400000")
        write_off_damaged_vehicle(damaged, reason="تلف في حادث نقل", user=self.user)
        damaged.refresh_from_db()
        keep.refresh_from_db()
        self.assertEqual(damaged.status, Vehicle.Status.DAMAGED)
        self.assertEqual(keep.status, Vehicle.Status.AVAILABLE)
        serial = ProductSerial.objects.get(company=self.company, serial_number="D1")
        self.assertEqual(serial.status, ProductSerial.Status.DAMAGED)
        self.assertEqual(self.balance("5200"), Decimal("600000.00"))
        self.assertEqual(self.balance("1200"), Decimal("400000.00"))
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("1.000"))
        self.assertEqual(stock.book_value, Decimal("400000.00"))
        movement = StockMovement.objects.get(
            company=self.company, source_type="cartrade_vehicle_writeoff", kind=StockMovement.Kind.DAMAGE
        )
        self.assertEqual(movement.quantity, Decimal("-1.000"))
        self.assertFalse(
            StockCostLayer.objects.filter(company=self.company, serial__serial_number="D1", quantity__gt=0).exists()
        )

    def test_write_off_uses_the_damaged_car_own_cost(self):
        """الشطب بتكلفة السيارة التالفة نفسها لا بأقدم طبقة في الموديل."""
        cheap = self.receive("C1", "300000")
        expensive = self.receive("C2", "900000")
        _, value, entry = write_off_damaged_vehicle(expensive, reason="حريق في المخزن", user=self.user)
        self.assertEqual(value, Decimal("900000.00"))
        self.assertIsNotNone(entry)
        self.assertEqual(self.balance("5200"), Decimal("900000.00"))
        cheap.refresh_from_db()
        self.assertEqual(cheap.status, Vehicle.Status.AVAILABLE)
        layer = StockCostLayer.objects.get(company=self.company, serial__serial_number="C1")
        self.assertEqual(layer.quantity, Decimal("1.000"))

    def test_damaged_car_cannot_be_sold_or_written_off_twice(self):
        """بعد الشطب: لا بيع ولا حجز ولا شطب ثانٍ — والسيريال لا يظهر متاحًا."""
        vehicle = self.receive("X1", "500000")
        write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)
        vehicle.refresh_from_db()
        with self.assertRaises(ValueError):
            write_off_damaged_vehicle(vehicle, reason="تلف مرة أخرى", user=self.user)
        with self.assertRaises(ValueError):
            sell_vehicle(
                vehicle,
                customer=self.customer,
                sale_price=Decimal("600000"),
                sale_date=datetime.date(2026, 1, 5),
                payment_method="CREDIT",
                tax_code=self.tax,
                user=self.user,
            )
        with self.assertRaises(ValueError):
            reserve_vehicle(
                vehicle,
                customer=self.customer,
                deposit_amount=Decimal("10000"),
                reserved_until=datetime.date(2026, 1, 20),
                treasury_account=self.cash,
                user=self.user,
            )

    def test_write_off_requires_a_reason(self):
        vehicle = self.receive("R1", "500000")
        with self.assertRaises(ValueError):
            write_off_damaged_vehicle(vehicle, reason="   ", user=self.user)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.status, Vehicle.Status.AVAILABLE)

    def test_reserved_car_must_be_released_before_write_off(self):
        """عربية محجوزة عليها عربون عميل: تُحرَّر أولًا، لا تُشطب تحت الحجز."""
        vehicle = self.receive("H1", "500000")
        reserve_vehicle(
            vehicle,
            customer=self.customer,
            deposit_amount=Decimal("20000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        with self.assertRaises(ValueError):
            write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)
