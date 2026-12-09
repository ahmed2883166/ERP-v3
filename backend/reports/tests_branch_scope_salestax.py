"""تصفية الفرع في تقرير ضريبة المبيعات والمشتريات.

الرقم على مستوى الشركة يفضل زي ما هو (نطاق الإقرار)، وعرض الفرع شريحة
صفوف على مستندات الفرع فقط، ومعاه تنبيه صريح إنه مش رقم الإقرار.
"""

import datetime
from decimal import Decimal

from core.models import Branch
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice

from .services import sales_tax
from .tests_tax import TaxReportBase

DAY = datetime.date(2027, 1, 15)


class SalesTaxBranchScopeTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        for branch, quantity in ((self.branch, "20"), (self.branch_b, "40")):
            Stock.objects.create(company=self.company, branch=branch, product=self.product, quantity=Decimal(quantity))
        self._sell("INV-A", self.branch, "10")
        self._sell("INV-B", self.branch_b, "30")

    def _sell(self, number, branch, qty):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=self.customer,
            number=number,
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_company_total_unchanged_and_branch_slice_marked(self):
        date_from, date_to = datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)
        everything = sales_tax(self.company, date_from, date_to)
        only_a = sales_tax(self.company, date_from, date_to, branch=self.branch)
        only_b = sales_tax(self.company, date_from, date_to, branch=self.branch_b)
        # الشركة كلها: 40 × 100 = 4000 قبل الضريبة و560 ضريبة.
        self.assertEqual(Decimal(everything["output"]["sales_subtotal"]), Decimal("4000.00"), everything["output"])
        self.assertEqual(Decimal(everything["output"]["net_output_tax"]), Decimal("560.00"), everything["output"])
        self.assertEqual(everything["branch_id"], None, everything["branch_id"])
        # الفرعان معًا = الشركة، بلا إعادة حساب.
        self.assertEqual(
            Decimal(only_a["output"]["net_output_tax"]) + Decimal(only_b["output"]["net_output_tax"]),
            Decimal(everything["output"]["net_output_tax"]),
        )
        self.assertEqual(Decimal(only_a["output"]["sales_subtotal"]), Decimal("1000.00"), only_a["output"])
        self.assertEqual(Decimal(only_b["output"]["sales_subtotal"]), Decimal("3000.00"), only_b["output"])
        # شريحة الفرع معنونة: رقم الفرع + تنبيه إنها مش رقم الإقرار.
        self.assertEqual(only_a["branch_id"], self.branch.pk, only_a["branch_id"])
        self.assertIn("شريحة فرع", only_a["branch_scope_note_ar"])
        self.assertIn("مستوى الشركة", only_a["branch_scope_note_ar"])
        self.assertIn("مستوى الشركة", everything["branch_scope_note_ar"])
