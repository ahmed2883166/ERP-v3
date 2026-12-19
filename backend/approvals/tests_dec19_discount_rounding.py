"""L-017 — نسبة الخصم في البوابة تُقرَّب لأعلى لا لأقرب قرش.

تقريب نصف-لأعلى كان يخفض 10.004% إلى 10.00% فتمرّ تحت حد 10%: كل مستند
يبخس أقل من 0.005% من النسبة، والقاعدة أن الحد لا يُتجاوز.
"""

from decimal import Decimal

from approvals.tests import ApprovalTests


class DiscountRoundingTests(ApprovalTests):
    def test_a_discount_just_over_the_cap_is_not_rounded_down(self):
        self._set_policy(sales_max_discount_pct="10")
        # 100 × 100 = 10000 إجمالي البنود، خصم مستند 1000.40 = 10.004%.
        invoice = self._create_sales_invoice(discount_total="1000.40", qty="100")
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الخصم", str(resp.content, "utf-8"))

    def test_a_discount_under_the_cap_still_passes(self):
        self._set_policy(sales_max_discount_pct="10")
        # 999.90 من 10000 = 9.999% — تحت الحد، ويبقى تحته بعد التقريب لأعلى.
        invoice = self._create_sales_invoice(discount_total="999.90", qty="100")
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal("999.90"), Decimal(resp.data["discount_total"]))
