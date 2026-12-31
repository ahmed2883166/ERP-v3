"""دفتر حركة المخزون: أسماء المخازن في صفوف المطابقة من شركة التقرير وحدها.

`warehouse_names` كانت تُقرأ بلا فلتر شركة، فصفّ مخزون مربوط بمخزن شركة
أخرى (بيانات قديمة أو خلل ربط) يظهر باسم مخزن لا يخص التقرير. الفلتر
بالشركة يقصره على مخازن الشركة، والصف يبقى ظاهرًا بمعرّفه بلا اسم.
"""

from decimal import Decimal

from django.test import TestCase

from core.models import Branch, Company, Currency
from core.testing import unique_company_name
from reports.services import stock_ledger
from reports.tests_stock_ledger import make_company
from retail.models import Product, StockMovement
from warehouses.models import Warehouse


class StockLedgerWarehouseCompanyFilterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(company=self.company, name="حديد", sku="IRN-1")
        other_company = Company.objects.create(
            name=unique_company_name(), currency=Currency.objects.get(code="EGP"), country="EG"
        )
        other_branch = Branch.objects.create(company=other_company, name="فرع شركة أخرى")
        self.foreign_warehouse = Warehouse.objects.create(
            company=other_company, branch=other_branch, code="W-OTH", name="مخزن شركة أخرى"
        )
        # حركة بمخزن شركة أخرى: تُنشئ مفتاح مطابقة لهذا المخزن (حركة بلا طبقات
        # = فرق)، فيظهر صف باسم المخزن — وهو ما يجب ألا يُقرأ من شركة أخرى.
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.foreign_warehouse,
            product=self.product,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
            quantity=Decimal("5"),
            unit_cost=Decimal("10.0000"),
            source_type="goods_receipt",
            source_id="GRN-OTH",
        )

    def test_mismatch_row_hides_another_companys_warehouse_name(self):
        report = stock_ledger(self.company)
        rows = [
            row for row in report["reconciliation"]["mismatches"] if row["warehouse_id"] == self.foreign_warehouse.pk
        ]
        self.assertTrue(rows, "صف المطابقة لمخزن غير مخزن الشركة يجب أن يبقى ظاهرًا بمعرّفه")
        self.assertEqual(rows[0]["warehouse_name"], "")
        self.assertEqual(Decimal(rows[0]["difference"]), Decimal("5"))
