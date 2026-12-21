"""دفعة ٤ — تقارير منخفضة: إفصاح افتتاحي بلا فرع + حد طلب بلا تكرار."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseOrder, PurchaseOrderLine
from reports.services import ap_aging, ar_aging, stock_report
from reports.tests_ap_aging import make_company
from retail.models import Product, Stock
from warehouses.models import Warehouse


class Fix4ReportsScreensTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()

    def test_branch_aging_discloses_branchless_opening(self):
        create_customer_with_opening(company=self.company, name="عميل افتتاحي", opening_balance=Decimal("50000"))
        create_supplier_with_opening(company=self.company, name="مورّد افتتاحي", opening_balance=Decimal("30000"))

        ar = ar_aging(self.company, self.today, branch=self.branch)
        self.assertEqual(ar["total"], "0.00")
        self.assertIsNotNone(ar["branchless_opening_excluded"])
        self.assertEqual(ar["branchless_opening_excluded"]["count"], 1)
        self.assertEqual(ar["branchless_opening_excluded"]["total"], "50000.00")

        ap = ap_aging(self.company, self.today, branch=self.branch)
        self.assertEqual(ap["total"], "0.00")
        self.assertEqual(ap["branchless_opening_excluded"]["total"], "30000.00")

        # «كل الفروع» يشمل الافتتاحي فلا إفصاح استبعاد.
        self.assertIsNone(ar_aging(self.company, self.today)["branchless_opening_excluded"])

    def test_reorder_one_row_per_product_branch_with_suggested_and_incoming(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد طلبات", opening_balance=Decimal("0"))
        product = Product.objects.create(
            company=self.company,
            name="صنف منخفض",
            sku="FIX4-LOW",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            reorder_level=Decimal("10"),
        )
        for code, qty in (("WH-1", "2"), ("WH-2", "3")):
            warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, code=code, name=code)
            Stock.objects.create(
                company=self.company,
                branch=self.branch,
                warehouse=warehouse,
                product=product,
                quantity=Decimal(qty),
            )
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            quantity=Decimal("4"),
            received_quantity=Decimal("1"),
            unit_cost=Decimal("50"),
        )
        # مسودة لا وارد لها.
        draft = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            order_date=self.today,
            status=PurchaseOrder.Status.DRAFT,
        )
        PurchaseOrderLine.objects.create(order=draft, product=product, quantity=Decimal("99"), unit_cost=Decimal("50"))

        result = stock_report(self.company, branch_id=self.branch.pk)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(len(result["reorder_rows"]), 1)
        row = result["reorder_rows"][0]
        self.assertEqual(Decimal(row["branch_quantity"]), Decimal("5"))
        self.assertEqual(Decimal(row["suggested_quantity"]), Decimal("5"))
        self.assertEqual(Decimal(row["incoming_quantity"]), Decimal("3"))
        self.assertEqual(Decimal(row["net_suggested_quantity"]), Decimal("2"))


class Fix4InsuranceSnapshotTests(TestCase):
    def test_insurance_report_reads_cycle_snapshot_not_live_rule_set(self):
        from types import SimpleNamespace

        from reports.services import _insurance_config

        insurance = {
            "min_base": "2000",
            "max_base": "16700",
            "employee_rate": "11",
            "employer_rate": "18.75",
        }
        live = dict(insurance, max_base="10000")
        cycle = SimpleNamespace(
            company=SimpleNamespace(country="EG"),
            period_end=datetime.date(2026, 1, 31),
            rule_set_id=1,
            rule_set=SimpleNamespace(configuration={"insurance": live}),
            rule_configuration_snapshot={
                "insurance": insurance,
                "_snapshot": {"rule_set": 1},
            },
        )
        employee = SimpleNamespace(is_saudi_national=True)
        self.assertEqual(_insurance_config(cycle, employee)["max_base"], Decimal("16700"))
        # بلا لقطة: الحية كما كانت.
        cycle.rule_configuration_snapshot = {}
        self.assertEqual(_insurance_config(cycle, employee)["max_base"], Decimal("10000"))
