"""L-017 — نسبة الخصم في البوابة تُقرَّب لأعلى لا لأقرب قرش، وبنود الإضافة
لا تخفّفها.

تقريب نصف-لأعلى كان يخفض 10.004% إلى 10.00% فتمرّ تحت حد 10%: كل مستند
يبخس أقل من 0.005% من النسبة، والقاعدة أن الحد لا يُتجاوز. وكذلك بنود
الإضافة المرنة (توصيل/خدمة) كانت تدخل مقام النسبة وهي ليست قيمة بضاعة:
خصم 200 على بضاعة 1,000 مع إضافة 1,000 يظهر 10% بدل 20% ويمرّ بلا اعتماد.
"""

from decimal import Decimal

from accounting.services import get_account
from approvals.tests import ApprovalTests
from retail.models import SalesInvoiceAdjustmentItem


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


class DiscountRatioAdditionDilutionTests(ApprovalTests):
    """بنود الإضافة لا تخفّف نسبة الخصم في البوابة."""

    def _addition_item(self):
        return SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="توصيل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type="FIXED",
            value=Decimal("1000"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("0"),
            apply_by_default=False,
        )

    def _invoice_with_addition(self):
        """بضاعة 1,000 + إضافة 1,000، وخصم 200 = 20% من البضاعة."""
        item = self._addition_item()
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "10", "price": "100"}],
            "discount_total": "200",
            "adjustments": [{"item": item.pk, "amount": "1000"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_the_ratio_is_measured_against_goods_value_only(self):
        from approvals.services import sales_invoice_discount
        from retail.models import SalesInvoice

        invoice = self._invoice_with_addition()
        pct, amount = sales_invoice_discount(SalesInvoice.objects.get(pk=invoice["id"]))
        self.assertEqual(pct, Decimal("20.00"), f"النسبة {pct} والمبلغ {amount}")

    def test_the_posting_gate_refuses_it_without_approval(self):
        self._set_policy(sales_max_discount_pct="10")
        invoice = self._invoice_with_addition()
        self._approve_sales_invoice(invoice["id"])
        resp = self._post_sales_invoice(invoice["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الخصم", str(resp.content, "utf-8"))
