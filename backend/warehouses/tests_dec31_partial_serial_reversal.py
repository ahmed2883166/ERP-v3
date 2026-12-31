"""عكس جزئي لتحويل أصناف متتبعة بالسيريال — المستند العكسي يحمل سيريالات
الجزء المرجوع فقط.

كان `reverse_warehouse_transfer` ينسخ قائمة سيريالات البند الأصلي كاملة
إلى بند العكس مهما كانت الكمية المطلوبة، و`post_warehouse_transfer` يشترط
تساوي عدد السيريال مع كمية البند — فإرجاع وحدتين من تحويل خمس وحدات
مسلسلة يُرفض عند الترحيل: «عدد السيريال (5) لا يساوي كمية البند (2)».

الإصلاح: السيريالات تُختار من المنقول فعلًا في البند الأصلي، بترتيبها،
بلا سيريال سبق إرجاعه (لا يُختار مرتين) ومن المتاح في فرع الوجهة فقط،
بعدد الكمية المطلوبة. الباقي يظل مسجّلًا على البند الأصلي فلا يُفقد الأثر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, ProductSerial, Stock
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer


class PartialSerialReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SRC", name="مصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="DST", name="وجهة", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بالسيريال",
            sku="WT-SER-PART",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="wt-ser-partial",
            warehouse=self.wh_a,
            created_by=self.user,
            movement_date=datetime.date(2026, 12, 30),
        )
        self.serials = [f"SN-{index}" for index in range(1, 6)]
        for serial in self.serials:
            ProductSerial.objects.create(
                company=self.company, branch=self.branch, product=self.product, serial_number=serial
            )

    def _post_transfer(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date(2026, 12, 31),
            created_by=self.user,
        )
        WarehouseTransferLine.objects.create(
            transfer=transfer,
            product=self.product,
            quantity=Decimal("5"),
            serial_numbers=list(self.serials),
        )
        return post_warehouse_transfer(transfer, created_by=self.user)

    def _stock(self, warehouse):
        return Stock.objects.get(company=self.company, product=self.product, warehouse=warehouse).quantity

    def test_partial_reversal_carries_only_the_reversed_serials(self):
        transfer = self._post_transfer()
        line = transfer.lines.get()
        # بعد الترحيل: الخمسة في فرع الوجهة، ولا شيء في المصدر.
        self.assertEqual(self._stock(self.wh_a), Decimal("0"))
        self.assertEqual(self._stock(self.wh_b), Decimal("5"))

        reversal = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="إرجاع جزئي", quantities={line.pk: Decimal("2")}
        )

        reversal_line = reversal.lines.get()
        self.assertEqual(reversal_line.quantity, Decimal("2"))
        self.assertEqual(len(reversal_line.serial_numbers), 2)
        # السيريالات المرجوعة هي أول سيريالين في البند الأصلي، وعادت للمصدر.
        self.assertEqual(reversal_line.serial_numbers, ["SN-1", "SN-2"])
        for serial in ("SN-1", "SN-2"):
            self.assertEqual(ProductSerial.objects.get(serial_number=serial).branch_id, self.branch.pk)
        # الثلاثة الباقية ما زالت في الوجهة ومسجّلة على البند الأصلي.
        self.assertEqual(ProductSerial.objects.filter(branch=self.branch2, product=self.product).count(), 3)
        self.assertEqual(sorted(line.serial_numbers), self.serials)
        # حركة المخزون: ٢ رجعت للمصدر بتكلفتها (٢ × ٥٠)، و٣ بقيت في الوجهة.
        self.assertEqual(self._stock(self.wh_a), Decimal("2"))
        self.assertEqual(self._stock(self.wh_b), Decimal("3"))

        # عكس الباقي (٣) يعمل بعد الجزء الأول.
        second = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="باقي الكمية", quantities={line.pk: Decimal("3")}
        )
        second_line = second.lines.get()
        self.assertEqual(second_line.quantity, Decimal("3"))
        self.assertEqual(second_line.serial_numbers, ["SN-3", "SN-4", "SN-5"])
        self.assertEqual(self._stock(self.wh_a), Decimal("5"))
        self.assertEqual(self._stock(self.wh_b), Decimal("0"))
        self.assertEqual(ProductSerial.objects.filter(branch=self.branch, product=self.product).count(), 5)
        with self.assertRaisesMessage(ValueError, "معكوس بالكامل"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="زيادة")

    def test_second_partial_reversal_does_not_pick_a_serial_twice(self):
        transfer = self._post_transfer()
        line = transfer.lines.get()
        first = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="جزء أول", quantities={line.pk: Decimal("2")}
        )
        second = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="جزء ثانٍ", quantities={line.pk: Decimal("2")}
        )

        first_serials = set(first.lines.get().serial_numbers)
        second_serials = set(second.lines.get().serial_numbers)
        self.assertEqual(len(first_serials), 2)
        self.assertEqual(len(second_serials), 2)
        self.assertFalse(first_serials & second_serials)
        self.assertEqual(self._stock(self.wh_b), Decimal("1"))
        self.assertEqual(ProductSerial.objects.filter(branch=self.branch2, product=self.product).count(), 1)

    def test_serial_already_out_of_the_destination_is_not_picked(self):
        transfer = self._post_transfer()
        line = transfer.lines.get()
        # SN-1 خرج من الوجهة (بيع) — لا يصلح للعكس.
        sold = ProductSerial.objects.get(serial_number="SN-1")
        sold.status = ProductSerial.Status.SOLD
        sold.save(update_fields=["status"])

        reversal = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="إرجاع جزئي", quantities={line.pk: Decimal("2")}
        )

        self.assertEqual(reversal.lines.get().serial_numbers, ["SN-2", "SN-3"])
        self.assertEqual(ProductSerial.objects.get(serial_number="SN-1").branch_id, self.branch2.pk)
