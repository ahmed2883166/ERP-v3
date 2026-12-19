"""L-017 — نسبة الخصم في البوابة تُقرَّب لأعلى لا لأقرب قرش.

تقريب نصف-لأعلى كان يخفض 10.004% إلى 10.00% فتمرّ تحت حد 10%: كل مستند
يبخس أقل من 0.005% من النسبة، والقاعدة أن الحد لا يُتجاوز.
"""

from decimal import Decimal

from approvals.tests import ApprovalTests


class DiscountRoundingTests(ApprovalTests):
    def test_a_discount_just_over_the_cap_is_not_rounded_down(self):
        self._set_policy(sales_max_discount_pct="10")
        # 100 × 10 = 1000 إجمالي البنود (المخزون ١٠ فقط — كمية ١٠٠ كانت
        # تُرفض بنقص المخزون فتُرجع 400 لسبب آخر غير الخصم)، خصم 100.04 = 10.004%.
        invoice = self._create_sales_invoice(discount_total="100.04", qty="10")
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الخصم", str(resp.content, "utf-8"))

    def test_a_discount_under_the_cap_still_passes(self):
        self._set_policy(sales_max_discount_pct="10")
        # 99.99 من 1000 = 9.999% — تحت الحد، ويبقى تحته بعد التقريب لأعلى (10.00
        # لا تتجاوز 10). الكمية ١٠ في حدود المخزون المتاح.
        invoice = self._create_sales_invoice(discount_total="99.99", qty="10")
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal("99.99"), Decimal(resp.data["discount_total"]))
