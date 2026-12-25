"""مراجعة 14/12/2026 — خصم فاتورة بعملة أجنبية في حد الاعتماد.

الثغرة: sales_invoice_discount كان يحوّل خصم البنود من عملة الفاتورة
إلى الأساسي بـ«القسمة» على سعر الصرف. فاتورة دولارية بسعر 50: خصم 100
دولار يظهر 2 جنيه فيمر تحت حد الاعتماد بلا اعتماد مالي. التحويل في
بقية البرنامج ضرب في السعر (base = fc × rate).
"""

from decimal import Decimal

from django.test import SimpleTestCase

from approvals.services import sales_invoice_discount


class _Line:
    """بند فاتورة: الكمية وسعر الوحدة لازم وجودهما — حساب الخصم يقرأ
    إجمالي البنود من (الكمية × السعر)، وستَب بلا `quantity` يرمي
    AttributeError بدل أن يقيس التحويل في السعر."""

    def __init__(self, discount, quantity=Decimal("1"), unit_price=Decimal("0")):
        self.discount_amount = discount
        self.quantity = quantity
        self.unit_price = unit_price


class _Manager:
    def __init__(self, lines):
        self._lines = list(lines)

    def all(self):
        return list(self._lines)


class _Invoice:
    """فاتورة بعملة أجنبية: بند بـ1000 دولار وخصمه 100 دولار."""

    def __init__(self):
        self.exchange_rate = Decimal("50")
        # الكمية ٢ × ٥٥٠ = ١١٠٠ دولار إجمالي البنود: كمية أكبر من ١ حتى
        # يقيس التست ضرب الخصم في الكمية والسعر، لا بندًا واحدًا بكمية ١.
        self.lines = _Manager([_Line(Decimal("100"), quantity=Decimal("2"), unit_price=Decimal("550"))])
        self.subtotal_fc = Decimal("1000")
        self.discount_total_fc = Decimal("0")
        self.discount_total = Decimal("0")
        # خصم تعديل السعر اليدوي وبنود الخصم المرنة: الحساب يقرأهما، وستَب
        # بلا أحدهما يرمي AttributeError بدل أن يقيس ما سُمّي له.
        self.manual_price_discount = Decimal("0")
        self.adjustments = _Manager([])


class ForeignInvoiceDiscountTests(SimpleTestCase):
    def test_line_discount_is_multiplied_by_rate(self):
        pct, amount_base = sales_invoice_discount(_Invoice())
        # 100 دولار × 50 = 5000 جنيه، لا 2 جنيه.
        self.assertEqual(amount_base, Decimal("5000.00"))
        # النسبة من إجمالي البنود قبل الخصم: 100 ÷ 1100 = 9.0909%.
        # كانت تُقرَّب نصف-لأعلى فتصير 9.09، وبعد L-017 تُقرَّب **لأعلى**
        # (الحد لا يُبخس) فتصير 9.10. التست يقيس الضرب في السعر لا التقريب،
        # فالرقم يتحدّث مع القاعدة الجديدة.
        self.assertEqual(pct, Decimal("9.10"))
