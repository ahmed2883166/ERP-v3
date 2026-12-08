"""Sales-by-customer report must scope invoices and returns to the selected branch."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import sales_by_customer
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, post_sales_return, submit_sales_invoice
from retail.tests import make_approver


class SalesByCustomerBranchTests(TestCase):
    def test_selected_branch_filters_both_invoices_and_returns(self):
        company, branch_a, user = make_company()
        branch_b = Branch.objects.create(company=company, name="فرع ب")
        approvers = {branch_a.pk: make_approver(company, branch_a), branch_b.pk: make_approver(company, branch_b)}
        customer = create_customer_with_opening(company=company, name="عميل الفروع", opening_balance=0)
        product = Product.objects.create(
            company=company, name="صنف", sku="BR-SALES-1",
            purchase_price=Decimal("20"), sale_price=Decimal("100"), cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        invoices = []
        for idx, branch in enumerate((branch_a, branch_b), start=1):
            Stock.objects.create(company=company, branch=branch, product=product, quantity=Decimal("5"))
            invoice = SalesInvoice.objects.create(
                company=company, branch=branch, customer=customer,
                number=f"BR-SALES-{idx}", invoice_date=datetime.date.today(),
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
            )
            line = SalesInvoiceLine.objects.create(
                invoice=invoice, product=product, quantity=Decimal("2"),
                unit_price=Decimal("100"), tax_rate=Decimal("0"),
            )
            submit_sales_invoice(invoice, user=user)
            approve_sales_invoice(invoice, user=approvers[branch.pk])
            post_sales_invoice(invoice, created_by=user)
            invoices.append((invoice, line))

        ret = SalesReturn.objects.create(
            company=company, branch=branch_b, customer=customer,
            sales_invoice=invoices[1][0], number="BR-RET-2", return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret, product=product, invoice_line=invoices[1][1],
            quantity=Decimal("1"), unit_price=Decimal("100"), tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=user)

        today = datetime.date.today()
        result_a = sales_by_customer(company, today, today, branch=branch_a)
        result_b = sales_by_customer(company, today, today, branch=branch_b)
        self.assertEqual(Decimal(result_a["rows"][0]["sales"]), Decimal("200.00"))
        self.assertEqual(Decimal(result_a["rows"][0]["returns"]), Decimal("0.00"))
        self.assertEqual(Decimal(result_a["total_net_sales"]), Decimal("200.00"))
        self.assertEqual(Decimal(result_b["rows"][0]["sales"]), Decimal("200.00"))
        self.assertEqual(Decimal(result_b["rows"][0]["returns"]), Decimal("100.00"))
        self.assertEqual(Decimal(result_b["total_net_sales"]), Decimal("100.00"))
