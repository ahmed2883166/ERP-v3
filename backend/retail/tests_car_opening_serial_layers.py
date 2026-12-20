"""CAR-5 — الرصيد الافتتاحي للسيارات: سيريالات + طبقة موسومة لكل سيريال.

الافتتاحي كان لا ينشئ سيريالات أصلًا (فلا يُباع الرصيد العالق)، ثم صار
ينشئها لكن طبقة الافتتاح تبقى بلا سيريال: بيع سيارة افتتاحية يتصرف FIFO
من أقدم طبقة في الموديل — نفس عيب CAR-1 على الافتتاحي.

هذا الملف يفشل قبل الربط: طبقة واحدة بكمية ٢ وبلا سيريال.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from django.test import TestCase
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, ProductSerial, StockCostLayer
from retail.services import create_opening_stock, reverse_opening_stock
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class OpeningStockSerialLayerTests(TestCase):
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
        self.product = Product.objects.create(
            company=self.company, name="تويوتا كورولا", sku="COR", tracking_mode=Product.TrackingMode.SERIAL
        )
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

    def test_opening_stock_binds_each_layer_to_its_serial(self):
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("600000"),
            opening_date=datetime.date(2026, 1, 1),
            serial_numbers=["OPEN-1", "OPEN-2"],
            created_by=self.user,
        )

        layers = StockCostLayer.objects.filter(company=self.company, product=self.product).order_by("id")
        self.assertEqual(layers.count(), 2)
        self.assertEqual(
            sorted(layer.serial.serial_number for layer in layers),
            ["OPEN-1", "OPEN-2"],
        )
        for layer in layers:
            self.assertEqual(layer.quantity, Decimal("1.000"))
            self.assertEqual(layer.unit_cost, Decimal("600000.0000"))
        self.assertEqual(
            ProductSerial.objects.filter(company=self.company, product=self.product).count(),
            2,
        )

    def test_opening_stock_reversal_still_works_after_binding(self):
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("600000"),
            opening_date=datetime.date(2026, 1, 1),
            serial_numbers=["OPEN-3"],
            created_by=self.user,
        )
        reverse_opening_stock(entry, reason="خطأ في الرصيد الافتتاحي", created_by=self.user)
        self.assertFalse(ProductSerial.objects.filter(company=self.company, serial_number="OPEN-3").exists())
        self.assertEqual(
            StockCostLayer.objects.filter(company=self.company, product=self.product, quantity__gt=0).count(),
            0,
        )
