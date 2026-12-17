"""دفعة إصلاحات المخزون (ديسمبر ٢٠٢٦): تسوية متعددة المخازن وقيد تحويل واحد.

- تسوية المخزون: الرصيد الدفتري للبند = مجموع أرصدة الفرع (نفس نطاق
  مقارنة الترحيل)، فلا تُرفض تسوية منتج له رصيد في أكثر من مخزن.
- تحويل المخزون بين فرعين: قيد 1200 واحد لكل التحويل، لا قيد لكل بند.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockTransfer, StockTransferLine
from retail.services import post_stock_adjustment, post_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


def _product(company, sku):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
    )


class AdjustmentAcrossWarehousesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="ADJ-A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="ADJ-B", name="مخزن ب")
        cls.product = _product(cls.company, "ADJ-MULTI")
        for warehouse, qty in ((cls.wh_a, 6), (cls.wh_b, 4)):
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=cls.product,
                quantity=Decimal(str(qty)),
                unit_cost=Decimal("50"),
                source_type="test",
                source_id=f"adj-{warehouse.code}",
                warehouse=warehouse,
            )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_adjustment(self, counted):
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "branch": self.branch.pk,
                "adjustment_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "counted_quantity": str(counted)}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return StockAdjustment.objects.get(pk=resp.data["id"])

    def test_system_quantity_is_branch_total_across_warehouses(self):
        adjustment = self._create_adjustment(11)
        # مجموع الفرع (٦ + ٤) لا أول صف Stock.
        self.assertEqual(adjustment.lines.get().system_quantity, Decimal("10"))

    def test_adjustment_on_multi_warehouse_product_posts(self):
        adjustment = self._create_adjustment(11)
        post_stock_adjustment(adjustment, created_by=self.user)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        total = Stock.objects.filter(company=self.company, branch=self.branch, product=self.product).aggregate(
            total=Sum("quantity")
        )["total"]
        self.assertEqual(total, Decimal("11"))


class SingleTransferJournalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة", is_main=False)
        cls.products = [_product(cls.company, "TRF-ONE"), _product(cls.company, "TRF-TWO")]
        for product in cls.products:
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=product,
                quantity=Decimal("5"),
                unit_cost=Decimal("50"),
                source_type="test",
                source_id=f"trf-{product.sku}",
            )
        cls.transfer = StockTransfer.objects.create(
            company=cls.company,
            from_branch=cls.branch,
            to_branch=cls.branch2,
            number="TRF-SINGLE-1",
            transfer_date=datetime.date.today(),
        )
        for product in cls.products:
            StockTransferLine.objects.create(transfer=cls.transfer, product=product, quantity=Decimal("2"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.transfer.refresh_from_db()

    def test_two_lines_post_one_journal(self):
        post_stock_transfer(self.transfer, created_by=self.user)
        entries = JournalEntry.objects.filter(source_type="stock_transfer", source_id="TRF-SINGLE-1")
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        lines = list(entry.lines.select_related("account").all())
        # القيد يمرّ عبر حساب جاري بين الفروع (1900): طرفان لكل فرع،
        # فالإجمالي ٤٠٠ (٢٠٠ لكل فرع) ومتوازن، وصافي 1900 على مستوى
        # الشركة صفر، وحركة 1200 = ٢٠٠ مدين و٢٠٠ دائن.
        self.assertEqual(sum(line.debit for line in lines), Decimal("400"))
        self.assertEqual(sum(line.credit for line in lines), Decimal("400"))
        by_account = {}
        for line in lines:
            net = by_account.setdefault(line.account.code, Decimal("0"))
            by_account[line.account.code] = net + line.debit - line.credit
        self.assertEqual(by_account["1200"], Decimal("0"))
        self.assertEqual(by_account["1900"], Decimal("0"))
        self.assertEqual(sum(line.debit for line in lines if line.account.code == "1200"), Decimal("200"))
        # كل فرع متوازن وحده.
        for branch_id in {line.branch_id for line in lines}:
            branch_lines = [line for line in lines if line.branch_id == branch_id]
            self.assertEqual(sum(line.debit for line in branch_lines), sum(line.credit for line in branch_lines))
