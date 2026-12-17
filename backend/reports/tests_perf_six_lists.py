"""SQL counts for six normal list requests, with one versus 30 rows."""

from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from assets.models import (
    Asset,
    AssetAdjustment,
    AssetCategory,
    AssetComponent,
    AssetDepreciation,
    AssetImpairmentReversal,
)
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockCostLayer
from treasury.models import TreasuryAccount, TreasuryTransaction
from warehouses.models import Warehouse


class SixListQueryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.today = timezone.localdate()
        self.cash_gl = get_account(self.company, "1000")
        self.revenue_gl = get_account(self.company, "4000")
        self.cash = TreasuryAccount.objects.create(company=self.company, name="Test cash", account=self.cash_gl)
        self.customer = Customer.objects.create(company=self.company, name="Test customer")
        self.category = AssetCategory.objects.create(company=self.company, code="TEST", name_ar="Test category")

    def _add_rows(self, first, stop):
        for i in range(first, stop):
            product = Product.objects.create(company=self.company, name=f"Product {i}", sku=f"P{i}")
            supplier = Supplier.objects.create(company=self.company, name=f"Supplier {i}")
            journal = JournalEntry.objects.create(
                company=self.company, branch=self.branch, number=f"J{i}", entry_date=self.today
            )
            JournalLine.objects.create(entry=journal, account=self.cash_gl, debit=10)
            JournalLine.objects.create(entry=journal, account=self.revenue_gl, credit=10)
            PurchaseInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=supplier,
                number=f"PI{i}",
                invoice_date=self.today,
                due_date=self.today,
                status=PurchaseInvoice.Status.POSTED,
                total=10,
                journal_entry=journal,
            )
            invoice = SalesInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                number=f"SI{i}",
                invoice_date=self.today,
                status=SalesInvoice.Status.POSTED,
            )
            SalesInvoiceLine.objects.create(invoice=invoice, product=product, quantity=1, unit_price=10)
            Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=5)
            TreasuryTransaction.objects.create(
                company=self.company,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=10,
                transaction_date=self.today,
                treasury_account=self.cash,
                counterpart_account=self.revenue_gl,
                journal_entry=journal,
            )
            asset = Asset.objects.create(
                company=self.company,
                branch=self.branch,
                category=self.category,
                code=f"A{i}",
                name_ar=f"Asset {i}",
                acquisition_date=self.today,
                depreciation_start_date=self.today,
                original_cost=1000,
                useful_life_months=12,
                asset_account=self.cash_gl,
                accumulated_depreciation_account=self.cash_gl,
                depreciation_expense_account=self.revenue_gl,
                disposal_gain_account=self.revenue_gl,
                disposal_loss_account=self.revenue_gl,
            )
            AssetComponent.objects.create(
                asset=asset, code="C", name_ar="Component", original_cost=200, useful_life_months=12
            )

    def _measure(self, expected):
        endpoints = {
            "AP": "/api/reports/ap-aging/",
            "sales": "/api/retail/invoices/",
            "assets": "/api/assets/assets/",
            "treasury": "/api/treasury/transactions/",
            "stock": "/api/retail/stock/",
            "journals": "/api/accounting/journals/",
        }
        counts = {}
        for name, url in endpoints.items():
            with CaptureQueriesContext(connection) as capture:
                response = self.client.get(url, {"company": self.company.pk, "page_size": 50})
            self.assertEqual(response.status_code, 200, (name, response.data))
            data = response.data
            if name == "AP":
                self.assertEqual(Decimal(data["total"]), Decimal(10 * expected))
            else:
                rows = data["results"] if isinstance(data, dict) else data
                self.assertEqual(len(rows), expected, name)
            counts[name] = len(capture)
            print(f"SQL {name:10} rows={expected:2} queries={len(capture)}", flush=True)
        return counts

    def test_list_query_count_does_not_grow_per_row(self):
        self._add_rows(1, 2)
        small = self._measure(1)
        self._add_rows(2, 31)
        large = self._measure(30)
        for name in small:
            with self.subTest(screen=name):
                self.assertLessEqual(large[name], small[name] + 1)

    def test_asset_list_retains_detail_values_for_all_and_current_month(self):
        self._add_rows(1, 2)
        asset = Asset.objects.get(company=self.company)
        current = JournalEntry.objects.get(company=self.company, number="J1")
        component = asset.components.get()
        AssetDepreciation.objects.create(
            asset=asset, component=component, period_date=self.today, amount=40, journal_entry=current
        )
        future = self.today + timedelta(days=40)
        AssetDepreciation.objects.create(
            asset=asset, component=component, period_date=future, amount=30, journal_entry=current
        )
        AssetAdjustment.objects.create(
            asset=asset,
            component=component,
            kind=AssetAdjustment.Kind.IMPAIRMENT,
            event_date=self.today,
            amount=15,
            journal_entry=current,
        )
        for amount, status in [(5, AssetImpairmentReversal.Status.POSTED), (25, AssetImpairmentReversal.Status.DRAFT)]:
            AssetImpairmentReversal.objects.create(
                asset=asset,
                component=component,
                event_date=self.today,
                status=status,
                recoverable_value=200,
                hypothetical_book_value=200,
                carrying_amount_before=100,
                reversal_amount=amount,
            )
        params = {"company": self.company.pk}
        detail = self.client.get(f"/api/assets/assets/{asset.pk}/", params).data
        response = self.client.get("/api/assets/assets/", params)
        self.assertEqual(response.status_code, 200, response.data)
        payload = response.data
        listed = (payload["results"] if isinstance(payload, dict) else payload)[0]
        self.assertEqual(listed, detail)
        self.assertEqual(listed["accumulated_depreciation"], "80.00")
        self.assertEqual(listed["net_book_value"], "950.00")
        self.assertEqual(listed["components"][0]["net_book_value"], "120.00")

    def test_stock_cost_uses_warehouse_and_preserves_explicit_zero(self):
        self._add_rows(1, 2)
        legacy = Stock.objects.get(company=self.company)
        warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, name="Test warehouse", code="TW")
        assigned = Stock.objects.create(
            company=self.company, branch=self.branch, product=legacy.product, warehouse=warehouse, quantity=5
        )
        for located, qty, unit_cost in [(None, 2, "10"), (None, 3, "20"), (warehouse, 5, "80")]:
            StockCostLayer.objects.create(
                company=self.company,
                branch=self.branch,
                product=legacy.product,
                warehouse=located,
                quantity=qty,
                unit_cost=Decimal(unit_cost),
            )

        def costs():
            response = self.client.get("/api/retail/stock/", {"company": self.company.pk})
            self.assertEqual(response.status_code, 200, response.data)
            data = response.data
            return {row["id"]: row["average_cost"] for row in (data["results"] if isinstance(data, dict) else data)}

        self.assertEqual(costs(), {legacy.pk: "16.0000", assigned.pk: "80.0000"})
        Stock.objects.filter(pk=assigned.pk).update(average_cost_initialized=True, average_cost=0)
        self.assertEqual(costs(), {legacy.pk: "16.0000", assigned.pk: "0.0000"})
