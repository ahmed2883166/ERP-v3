"""قيمة إذن الاستلام: حقل على السيرفر يطابق قيد الترحيل.

العيب اللى اتقفل هنا: القيمة كانت تُجمع فى المتصفح، والقيد يُحسب على
الخادم — فرق تقريب بقرش يخلّى العمود يخالف القيد. والحقل لما اتحط فى
الـserializer الغلط (أو اتعرّف ومااتحطّش فى Meta.fields) كان الـendpoint
يرجع 500 عند مجرد بناء الـserializer.
"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from purchasing.serializers import GoodsReceiptNoteSerializer, PurchaseReturnSerializer


class SerializerFieldShapeTests(SimpleTestCase):
    """أى حقل معرَّف لازم يكون فى Meta.fields — وإلا الـendpoint يرجع 500."""

    def test_goods_receipt_value_is_exposed(self):
        fields = GoodsReceiptNoteSerializer().fields
        self.assertIn("value", fields)
        self.assertTrue(fields["value"].read_only)

    def test_purchase_return_has_no_value_field(self):
        # القيمة حقل إذن الاستلام وحده؛ وجودها هنا كان يعطى
        # "Field name 'value' is not valid for model 'PurchaseReturn'".
        self.assertNotIn("value", PurchaseReturnSerializer().fields)


class GoodsReceiptValueRoundingTests(SimpleTestCase):
    """التقريب سطر سطر مثل القيد، لا مجموع مقرَّب مرة واحدة."""

    def _value(self, lines):
        serializer = GoodsReceiptNoteSerializer()
        obj = SimpleNamespace(lines=SimpleNamespace(all=lambda: lines))
        return serializer.get_value(obj)

    def test_rounds_each_line_before_summing(self):
        # بندان ٠٫٢٠١ × ٥٫٠٠: القيد يقرّب كل سطر (١٫٠١) ثم يجمع = ٢٫٠٢.
        line = SimpleNamespace(
            base_quantity=lambda: Decimal("0.201"),
            base_unit_cost=lambda: Decimal("5.00"),
        )
        self.assertEqual(self._value([line, line]), "2.02")

    def test_whole_cent_lines_are_exact(self):
        line = SimpleNamespace(
            base_quantity=lambda: Decimal("12"),
            base_unit_cost=lambda: Decimal("1000.00"),
        )
        self.assertEqual(self._value([line]), "12000.00")

    def test_empty_receipt_is_zero(self):
        self.assertEqual(self._value([]), "0")
