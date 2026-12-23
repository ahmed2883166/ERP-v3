"""بند ١١ (جرد ٢٣ ديسمبر) — قيد واحد لكل تحويل، لا قيد لكل بند.

الشحن كان يرحّل قيد 1200/1900 داخل حلقة البنود، فيصدر للمستند الواحد
قيد لكل بند بنفس `source_type/source_id` — تصعب مطابقته وعكسه. القيد
الآن واحد بعد الحلقة، ومجموعه = مجموع بنود التحويل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, StockTransfer, StockTransferLine
from retail.services import receive_stock_transfer, ship_stock_transfer
from retail.tests import make_company


class OneTransferJournalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة قيد", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )

    def _receive(self, product, qty, cost):
        self._seq += 1
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"one-{self._seq}",
        )

    def test_shipping_a_multi_line_transfer_posts_one_journal_entry(self):
        first = self._product("ONE-A")
        second = self._product("ONE-B")
        self._receive(first, 10, 100)
        self._receive(second, 10, 50)
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number="TRF-ONE-1",
            transfer_date=self.today,
        )
        first_line = StockTransferLine.objects.create(
            transfer=transfer, product=first, quantity=Decimal("4")
        )
        StockTransferLine.objects.create(transfer=transfer, product=second, quantity=Decimal("6"))

        ship_stock_transfer(transfer, created_by=self.user)

        entries = JournalEntry.objects.filter(
            company=self.company, source_type="stock_transfer", source_id=transfer.number
        )
        self.assertEqual(entries.count(), 1)
        # ٤×١٠٠ + ٦×٥٠ = ٧٠٠: القيد الواحد يحمل مجموع البنود. كل تحويل
        # يظهر مرتين في القيد (مدين مخزون الوجهة + مدين 1900 في المصدر)،
        # فمجموع المدين = ٢ × قيمة التحويل.
        entry = entries.get()
        lines = list(entry.lines.select_related("account"))
        self.assertEqual(sum((line.debit for line in lines), Decimal("0")), Decimal("1400.00"))
        self.assertEqual(sum((line.credit for line in lines), Decimal("0")), Decimal("1400.00"))
        self.assertEqual(
            sum((line.debit for line in lines if line.account.code == "1900"), Decimal("0")),
            Decimal("700.00"),
        )
        # والاستلام يكمل الدورة بلا قيد إضافي (داخل فرع الوجهة).
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": first_line.pk, "quantity_received": "4"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(
            JournalEntry.objects.filter(
                company=self.company, source_type="stock_transfer", source_id=transfer.number
            ).count(),
            1,
        )
