"""المبيعات حسب العميل: عميل له مرتجع في الفترة بلا فاتورة جديدة يظهر
بمبيعات صفر وصافي سالب، ويدخل مرتجعه في إجمالي التقرير."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import dashboard_summary, sales_by_customer, sales_by_product
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, post_sales_return, submit_sales_invoice
from retail.tests import make_approver


class SalesByCustomerReturnOnlyTests(TestCase):
    def test_return_only_customer_appears_with_negative_net(self):
        company, branch, user = make_company()
        approver = make_approver(company, branch)
        customer = create_customer_with_opening(company=company, name="عميل مرتجع", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="صنف",
            sku="RET-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=company, branch=branch, product=product, quantity=Decimal("10"))

        today = datetime.date.today()
        month_start = today.replace(day=1)
        prev_month_day = month_start - datetime.timedelta(days=1)

        # فاتورة الشهر السابق 10,000.
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="INV-PREV",
            invoice_date=prev_month_day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("10"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(invoice, user=user)
        approve_sales_invoice(invoice, user=approver)
        post_sales_invoice(invoice, created_by=user)

        # مرتجع الشهر الحالي 4 وحدات = 4,000 بلا فاتورة جديدة.
        ret = SalesReturn.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            sales_invoice=invoice,
            number="SR-CUR",
            return_date=month_start,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=product,
            invoice_line=line,
            quantity=Decimal("4"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=user)

        result = sales_by_customer(company, month_start, today)
        self.assertEqual(len(result["rows"]), 1, result)
        row = result["rows"][0]
        self.assertEqual(row["customer_id"], customer.id)
        self.assertEqual(row["customer_name"], "عميل مرتجع")
        self.assertEqual(row["invoices_count"], 0)
        self.assertEqual(Decimal(row["sales"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["returns"]), Decimal("4000.00"))
        self.assertEqual(Decimal(row["net_sales"]), Decimal("-4000.00"))
        self.assertEqual(Decimal(result["total_net_sales"]), Decimal("-4000.00"))

        # المنتج أيضًا يظهر من المرتجع وحده بصافي سالب.
        by_product = sales_by_product(company, month_start, today)
        self.assertEqual(len(by_product["rows"]), 1, by_product)
        prow = by_product["rows"][0]
        self.assertEqual(prow["product_id"], product.id)
        self.assertEqual(Decimal(prow["quantity"]), Decimal("-4"))
        self.assertEqual(Decimal(prow["revenue"]), Decimal("-4000.00"))
        self.assertEqual(Decimal(prow["cogs"]), Decimal("-2000.00"))
        self.assertEqual(Decimal(prow["gross_profit"]), Decimal("-2000.00"))
        self.assertEqual(Decimal(by_product["total_revenue"]), Decimal("-4000.00"))

        # ولوحة المعلومات (أعلى المنتجات للشهر الحالي) تشمله.
        top = dashboard_summary(company, branch=branch)["top_products"]
        self.assertEqual(len(top), 1, top)
        self.assertEqual(top[0]["product_id"], product.id)
        self.assertEqual(Decimal(top[0]["revenue"]), Decimal("-4000.00"))
