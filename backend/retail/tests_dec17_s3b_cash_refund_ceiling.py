"""رد نقدي لمرتجع فاتورة آجلة لم تُحصّل — سقف الرد = المحصّل فعلًا.

فاتورة آجلة 100,000 غير مدفوعة + مرتجع كامل بحساب خزينة: الرد النقدي
كان 100,000 (الخزينة ‎-100,000) و1100 يبقى مدينًا 100,000 — العميل
مطالب بالثمن والشركة ردّت نقدًا بضاعة لم تقبض ثمنها. الصحيح: الرد
النقدي لا يتجاوز المحصّل (صفر هنا)، والباقي يخفّض 1100.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart, trial_balance
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from reports.services import ar_aging
from retail.models import Product, SalesReturn, Stock
from retail.tests import make_approver, submit_and_approve_invoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

INVOICE_DAY = datetime.date(2026, 4, 1)
RETURN_DAY = datetime.date(2026, 4, 10)


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0")).quantize(Decimal("0.01"))


class CashRefundCeilingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-refund-ceiling",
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
        # تمويل الدرج فعليًا في الأستاذ: رد نقدي على حساب بلا رصيد يتوقف
        # على بوابة الرصيد السالب لا على سقف الرد.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=INVOICE_DAY,
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.customer = create_customer_with_opening(company=self.company, name="عميل آجل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف رد",
            sku="SKU-REFUND-1",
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
                "lines": [{"product": self.product.pk, "quantity": "1000", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        from retail.models import SalesInvoice

        return SalesInvoice.objects.get(pk=invoice_id)

    def _pay_invoice(self, invoice, amount):
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": INVOICE_DAY.isoformat(),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _posted_cash_return(self, invoice, confirm_negative_treasury=False):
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
                        "quantity": "1000",
                        "unit_price": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        headers = {"HTTP_X_CONFIRM_NEGATIVE_TREASURY": "true"} if confirm_negative_treasury else {}
        resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json", **headers)
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesReturn.objects.get(pk=return_id)

    def test_uncollected_invoice_return_does_not_drain_the_treasury(self):
        invoice = self._posted_invoice()
        self.assertEqual(gl(self.company, "1100"), Decimal("100000.00"))
        self.cash.refresh_from_db()
        before = self.cash.current_balance

        # فاتورة لم يُحصَّل منها شيء: ردّ نقدي كامل كان يُخرج 100,000 من
        # الخزينة مقابل بضاعة لم يُقبض ثمنها. الحماية الآن بوابة تأكيد
        # صريح — الترحيل يتوقف برد 409 ولا يخرج نقد.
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
                        "quantity": "1000",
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
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertEqual(SalesReturn.objects.get(pk=return_id).status, SalesReturn.Status.DRAFT)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before)
        self.assertEqual(gl(self.company, "1100"), Decimal("100000.00"))

        # وبالتأكيد الصريح يمضي الرد كما هو معلن: نقد يخرج فعلًا، والذمة
        # تُخفَّض بالباقي.
        sales_return = self._posted_cash_return(invoice, confirm_negative_treasury=True)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before - Decimal("100000.00"))
        self.assertEqual(sales_return.refund_cash_amount, Decimal("100000.00"))
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(Decimal(ar_aging(self.company, RETURN_DAY)["total"]), Decimal("0.00"))
        rows = trial_balance(self.company, date_to=RETURN_DAY)["rows"]
        self.assertTrue(any(row["code"] == "1100" for row in rows))

    def test_fully_collected_invoice_return_refunds_cash_in_full(self):
        invoice = self._posted_invoice()
        self._pay_invoice(invoice, "100000")
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.cash.refresh_from_db()
        before = self.cash.current_balance

        sales_return = self._posted_cash_return(invoice)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before - Decimal("100000"))
        self.assertEqual(sales_return.refund_cash_amount, Decimal("100000.00"))
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(Decimal(ar_aging(self.company, RETURN_DAY)["total"]), Decimal("0.00"))
