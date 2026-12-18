"""مرتجع فاتورة مختلطة: النقد المردود لا يتجاوز النقد المحصّل فعلًا.

فاتورة 1,000 حُصّلت 400 نقدي + 600 بنك، ثم مرتجع كامل بحساب خزينة نقدية:
كان الرد النقدي 1,000 من الدرج — أي 600 لم تدخل الدرج قط. الصحيح: 400
نقدًا فقط، و600 رصيد دائن للعميل يخصم 1100 (أو يُردّ من البنك بمستند رد).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesReturn, Stock
from retail.tests import make_approver, submit_and_approve_invoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

INVOICE_DAY = datetime.date(2026, 4, 1)
RETURN_DAY = datetime.date(2026, 4, 10)


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0")).quantize(Decimal("0.01"))


class MixedPaymentRefundSourceTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-mixed-refund",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.approver = make_approver(self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        for account, name in ((self.cash, "تمويل الصندوق"), (self.bank, "تمويل البنك")):
            post_treasury_transaction(
                company=self.company,
                treasury_account=account,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("500000"),
                transaction_date=INVOICE_DAY,
                description=name,
                created_by=self.user,
            )
            account.refresh_from_db()
        self.customer = create_customer_with_opening(company=self.company, name="عميل مختلط", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مختلط",
            sku="SKU-MIXED-1",
            purchase_price=Decimal("60"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("1000"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_invoice(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": INVOICE_DAY.isoformat(),
                "lines": [{"product": self.product.pk, "quantity": "10", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _pay(self, invoice, treasury, amount):
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": treasury.pk,
                "receipt_date": INVOICE_DAY.isoformat(),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _posted_cash_return(self, invoice):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "treasury_account": self.cash.pk,
                "return_date": RETURN_DAY.isoformat(),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": "10",
                        "unit_price": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesReturn.objects.get(pk=return_id)

    def test_mixed_payment_return_refunds_cash_only_from_cash_collected(self):
        invoice = self._posted_invoice()
        self._pay(invoice, self.cash, "400")
        self._pay(invoice, self.bank, "600")
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.cash.refresh_from_db()
        before = self.cash.current_balance

        sales_return = self._posted_cash_return(invoice)

        self.cash.refresh_from_db()
        # 400 نقدًا فقط — الـ600 البنكية لم تدخل الدرج.
        self.assertEqual(sales_return.refund_cash_amount, Decimal("400.00"))
        self.assertEqual(self.cash.current_balance, before - Decimal("400"))
        # والباقي رصيد دائن للعميل يخصم 1100 (600).
        self.assertEqual(gl(self.company, "1100"), Decimal("-600.00"))

    def test_cash_only_payment_still_refunds_in_full(self):
        invoice = self._posted_invoice()
        self._pay(invoice, self.cash, "1000")
        self.cash.refresh_from_db()
        before = self.cash.current_balance

        sales_return = self._posted_cash_return(invoice)

        self.cash.refresh_from_db()
        self.assertEqual(sales_return.refund_cash_amount, Decimal("1000.00"))
        self.assertEqual(self.cash.current_balance, before - Decimal("1000"))
