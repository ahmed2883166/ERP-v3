"""بند M-109 (مراجعة 18/12) — تحويل المخازن يقبل المخزن العابر وجهة فيحبس المخزون.

المخزن العابر (`is_transit`) محطة عبور بين فرعين، لا مخزن عمل. قبوله وجهةً
كان ينقل الكمية وطبقات تكلفتها إلى محطة لا يخرج منها تحويل عادي (لا مصدر
لها في الشاشة)، فيختفي المخزون من أرصدة المخازن الفعلية.

الآن: الوجهة العابرة مرفوضة برسالة صريحة، وسطر المصدر = الوجهة مرفوض في
الموديل كذلك (كان في المسلسل وحده، فشاشة الإدارة تمرّ منه).
"""

import datetime

from django.core.exceptions import ValidationError
from django.test import TestCase

from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.serializers import WarehouseTransferSerializer


class TransitDestinationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.source = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SRC", name="مخزن المصدر", is_default=True
        )
        self.target = Warehouse.objects.create(company=self.company, branch=self.branch, code="DST", name="مخزن الوجهة")
        self.transit = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="TRN", name="عابر", is_transit=True
        )

    def _transfer(self, to_warehouse):
        return WarehouseTransfer(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.source,
            to_warehouse=to_warehouse,
            transfer_date=datetime.date(2027, 1, 15),
        )

    def test_transit_warehouse_is_refused_as_a_destination(self):
        with self.assertRaises(ValidationError):
            self._transfer(self.transit).full_clean()

    def test_normal_warehouse_is_accepted_as_a_destination(self):
        self._transfer(self.target).full_clean()

    def test_same_source_and_destination_is_refused_in_the_model(self):
        with self.assertRaises(ValidationError):
            self._transfer(self.source).full_clean()

    def test_serializer_refuses_transit_destination_with_a_field_error(self):
        serializer = WarehouseTransferSerializer(
            data={
                "branch": self.branch.pk,
                "from_warehouse": self.source.pk,
                "to_warehouse": self.transit.pk,
                "transfer_date": "2027-01-15",
                "lines": [],
            },
            context={"company": self.company, "request": None},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("to_warehouse", serializer.errors)

    def test_serializer_accepts_a_normal_destination(self):
        serializer = WarehouseTransferSerializer(
            data={
                "branch": self.branch.pk,
                "from_warehouse": self.source.pk,
                "to_warehouse": self.target.pk,
                "transfer_date": "2027-01-15",
                "lines": [],
            },
            context={"company": self.company, "request": None},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
