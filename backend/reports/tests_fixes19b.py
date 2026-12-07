"""fixes19 B: أنشطة عامة، متأخر بلا استحقاق، مخزن GRN، مرتبات، متوسط تكلفة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from hr.models import PayrollCycle, PayrollResult, PayrollRuleSet
from partners.models import Customer, Supplier
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder
from reports.services import ap_aging, ar_aging
from reports.tests_ap_aging import make_company
from retail.models import Product, SalesInvoice, Stock, StockCostLayer
from retail.serializers import StockSerializer
from warehouses.models import Warehouse


class Fixes19bTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="F19B",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def test_activities_allow_anonymous(self):
        resp = APIClient().get("/api/modules/activities/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(len(resp.data) > 0)

    def test_aging_overdue_falls_back_to_invoice_date(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SI-OLD",
            invoice_date=self.today - datetime.timedelta(days=5),
            due_date=None,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("700"),
        )
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SI-TODAY",
            invoice_date=self.today,
            due_date=None,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("300"),
        )
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["overdue"]), Decimal("700"))

        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-OLD",
            invoice_date=self.today - datetime.timedelta(days=5),
            due_date=None,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("900"),
        )
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["overdue"]), Decimal("900"))

    def test_grn_defaults_to_branch_warehouse_and_shows_name(self):
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="MAIN", name="المخزن الرئيسي", is_default=True
        )
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PO-1",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        line = order.lines.create(product=self.product, quantity=Decimal("10"), unit_cost=Decimal("50"))
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "lines": [{"purchase_order_line": line.pk, "received_quantity": "4"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["warehouse"], warehouse.pk)
        self.assertEqual(resp.data["warehouse_name"], "المخزن الرئيسي")
        self.assertEqual(GoodsReceiptNote.objects.get(pk=resp.data["id"]).warehouse_id, warehouse.pk)

    def test_payroll_cycle_requires_covering_ruleset(self):
        body = {
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "payment_date": "2027-02-05",
        }
        resp = self.client.post("/api/hr/payroll-cycles/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("rule_set", resp.data)

        ruleset = PayrollRuleSet.objects.create(
            company=self.company,
            country=self.company.country,
            name="قواعد 2027",
            effective_from=datetime.date(2027, 1, 1),
        )
        resp = self.client.post("/api/hr/payroll-cycles/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["rule_set"], ruleset.pk)
        self.assertEqual(resp.data["created_by"], self.user.pk)

    def test_payroll_creator_cannot_approve_own_cycle(self):
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            payment_date=datetime.date(2027, 2, 5),
            status=PayrollCycle.Status.CALCULATED,
            created_by=self.user,
        )
        from hr.models import Employee

        employee = Employee.objects.create(
            company=self.company,
            code="E19",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        PayrollResult.objects.create(
            cycle=cycle,
            employee=employee,
            basic_salary_snapshot=Decimal("10000"),
            earnings_total=Decimal("10000"),
            employee_deductions_total=Decimal("0"),
            employer_share_total=Decimal("0"),
            net_pay=Decimal("10000"),
            company_cost=Decimal("10000"),
        )
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.CALCULATED)

        other = User.objects.create_user(
            username="approver19",
            password="test-pass-123",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        from permissions.services import assign_role, seed_default_roles

        assign_role(other, seed_default_roles(self.company)["admin"], self.company, self.branch)
        self.client.force_authenticate(user=other)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_stock_average_cost_from_cost_layers(self):
        stock = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            average_cost=Decimal("0"),
        )
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("40"),
        )
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("6"),
            unit_cost=Decimal("50"),
        )
        data = StockSerializer(stock).data
        self.assertEqual(Decimal(data["average_cost"]), Decimal("46.0000"))
