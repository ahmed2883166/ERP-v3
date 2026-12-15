"""اختبارات دفتر حركة المخزون: الرصيد الجاري، المطابقة، وتقييم NRV."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from reports.services import stock_ledger
from retail.models import InventoryValuationAssessment, Product, StockCostLayer, StockMovement


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class StockLedgerTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(company=self.company, name="أسمنت", sku="CEM-1")

    def _move(self, quantity, when, kind=StockMovement.Kind.PURCHASE_RECEIPT, unit_cost="10.0000"):
        movement = StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            kind=kind,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="goods_receipt",
            source_id="GRN-1",
        )
        StockMovement.objects.filter(pk=movement.pk).update(created_at=when)
        return movement

    def _layer(self, quantity, unit_cost="10.0000"):
        return StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
        )

    def test_balance_carries_from_before_the_period(self):
        self._move("100.000", timezone.now() - datetime.timedelta(days=40))
        self._move("-30.000", timezone.now(), kind=StockMovement.Kind.SALE)
        self._layer("70.000")

        ledger = stock_ledger(
            self.company,
            date_from=timezone.localdate() - datetime.timedelta(days=1),
            date_to=timezone.localdate(),
        )

        # حركة الفترة واحدة فقط، ورصيدها بعد الحركة 70 لا 30.
        self.assertEqual(ledger["count"], 1)
        self.assertEqual(ledger["rows"][0]["balance_after"], "70.000")
        self.assertEqual(ledger["totals"]["closing_quantity"], "70.000")
        self.assertTrue(ledger["reconciliation"]["ok"])

    def test_layer_mismatch_is_reported_not_hidden(self):
        self._move("100.000", timezone.now())
        self._layer("90.000")

        ledger = stock_ledger(self.company)

        self.assertFalse(ledger["reconciliation"]["ok"])
        mismatch = ledger["reconciliation"]["mismatches"][0]
        self.assertEqual(mismatch["ledger_quantity"], "100.000")
        self.assertEqual(mismatch["layers_quantity"], "90.000")
        self.assertEqual(mismatch["difference"], "10.000")

    def test_valuation_flags_cost_above_nrv(self):
        self._move("10.000", timezone.now(), unit_cost="50.0000")
        self._layer("10.000", unit_cost="50.0000")
        InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            assessment_date=timezone.localdate(),
            nrv_per_unit=Decimal("40.0000"),
            quantity=Decimal("10.000"),
            status=InventoryValuationAssessment.Status.POSTED,
        )

        ledger = stock_ledger(self.company)

        row = ledger["valuation"][0]
        self.assertEqual(row["cost_value"], "500.00")
        self.assertEqual(row["nrv_value"], "400.00")
        self.assertTrue(row["at_risk"])
        self.assertEqual(ledger["at_risk_count"], 1)

    def test_nrv_movement_value_comes_from_the_adjustment_not_quantity(self):
        """حركة NRV بكمية صفر: قيمتها مبلغ التخفيض لا صفر."""
        assessment = InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            assessment_date=timezone.localdate(),
            nrv_per_unit=Decimal("40.0000"),
            quantity=Decimal("10.000"),
            book_value_before=Decimal("500.00"),
            book_value_after=Decimal("400.00"),
            adjustment_amount=Decimal("100.00"),
            status=InventoryValuationAssessment.Status.POSTED,
        )
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            kind=StockMovement.Kind.NRV_WRITE_DOWN,
            quantity=Decimal("0"),
            unit_cost=Decimal("40.0000"),
            source_type="nrv_assessment",
            source_id=str(assessment.pk),
        )
        self._layer("10.000", unit_cost="40.0000")

        ledger = stock_ledger(self.company)

        row = next(r for r in ledger["rows"] if r["kind"] == "NRV_WRITE_DOWN")
        self.assertEqual(row["quantity"], "0.000")
        self.assertEqual(row["value"], "-100.00")
