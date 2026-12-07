from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from accounting.services import money
from retail.services import compute_doc_totals
from tax.services import _to_cents as tax_money


class RoundingPolicyTests(SimpleTestCase):
    def test_half_up_not_half_even(self):
        # HALF_EVEN كان يعطي 0.12؛ السياسة الموحدة نصف لأعلى.
        self.assertEqual(money("0.125"), Decimal("0.13"))
        self.assertEqual(money("0.135"), Decimal("0.14"))
        self.assertEqual(tax_money(Decimal("0.125")), Decimal("0.13"))

    def test_invoice_line_tax_sum_matches_vat_figure(self):
        # 3 بنود × 0.89 بضريبة 14%: ضريبة البند 0.1246 ← 0.12،
        # والمجموع 0.36 هو رقم الإقرار (مجموع البنود لا إعادة حساب الإجمالي).
        lines = [SimpleNamespace(line_total=Decimal("0.89"), tax_rate=Decimal("14")) for _ in range(3)]
        subtotal, _discount, tax_total, total = compute_doc_totals(lines)
        per_line = sum(tax_money(line.line_total * line.tax_rate / 100) for line in lines)
        self.assertEqual(subtotal, Decimal("2.67"))
        self.assertEqual(tax_total, per_line)
        self.assertEqual(tax_total, Decimal("0.36"))
        self.assertEqual(total, Decimal("3.03"))
