"""دفعة ١٤ ديسمبر — مخزون: تحويل لا ينقل سيريالًا من فرع ثالث.

القاعدة: سيريال التحويل يجب أن يكون في فرع التحويل المصدر؛ رقم السيريال
وحده لم يكن كافيًا فيُنقل سيريال فرع آخر ويظهر في الوجهة بلا شحنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, ProductSerial, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from retail.tracking import create_serials


class TransferSerialsSourceBranchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع وجهة", is_main=False)
        self.branch3 = Branch.objects.create(company=self.company, name="فرع ثالث", is_main=False)
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="جهاز",
            sku="SER-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        for branch, serials in ((self.branch, ["SRC-1"]), (self.branch3, ["OTHER-1"])):
            receive_stock(
                company=self.company,
                branch=branch,
                product=self.product,
                quantity=Decimal("1"),
                unit_cost=Decimal("100"),
                source_type="test",
                source_id=f"recv-{serials[0]}",
            )
            create_serials(company=self.company, branch=branch, product=self.product, serial_numbers=serials)

    def _transfer(self, serials):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-{'-'.join(serials)}",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal("1"), serial_numbers=serials
        )
        return transfer

    def test_serial_from_third_branch_refused(self):
        transfer = self._transfer(["OTHER-1"])
        with self.assertRaises(ValueError) as ctx:
            post_stock_transfer(transfer, created_by=self.user)
        self.assertIn("فرع التحويل", str(ctx.exception))
        self.assertEqual(
            ProductSerial.objects.get(serial_number="OTHER-1").branch_id,
            self.branch3.pk,
        )

    def test_serial_from_source_branch_moves(self):
        transfer = self._transfer(["SRC-1"])
        post_stock_transfer(transfer, created_by=self.user)
        self.assertEqual(ProductSerial.objects.get(serial_number="SRC-1").branch_id, self.branch2.pk)
