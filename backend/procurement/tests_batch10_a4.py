"""دفعة 10 — A4: استرداد نقدي لعميل لا يدخل مستحق العميل ولا أعمار الديون.

قيد الاسترداد مدين 1100 (المال خرج للعميل، فعاد مستحقًا عليه). المستحق
الفرعي والأعمار كانا يحسبان من الفواتير والتخصيصات والمرتجعات فقط،
فيقلّان عن رصيد 1100 بمقدار الاستردادات المرحّلة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import CustomerRefund
from procurement.services import post_customer_refund
from retail.costing import receive_stock
from retail.models import CustomerReceipt, Product, SalesInvoice
from retail.services import customer_outstanding, sales_invoice_payment_map
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة استرداد العميل")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CustomerRefundAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("300"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A4-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            cost_method="AVG",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.today = datetime.date(2026, 12, 1)

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _credit_invoice(self, total="1000"):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("400"),
            created_by=self.user,
        )
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": total, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def _receipt(self, amount="1000"):
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": str(self.today),
                "amount": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return CustomerReceipt.objects.get(pk=resp.data["id"])

    def _refund(self, receipt, amount):
        refund = CustomerRefund.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            receipt=receipt,
            treasury_account=self.cash,
            refund_date=self.today,
            amount=Decimal(amount),
        )
        return post_customer_refund(refund, user=self.user)

    def test_refund_reopens_customer_receivable_and_aging(self):
        invoice = self._credit_invoice()
        receipt = self._receipt()
        # قبل الاسترداد: نأخذ الأرصدة كأساس للمقارنة.
        before = customer_outstanding(self.company, self.customer)
        gl_before = self._gl("1100")
        row_before = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"]

        self._refund(receipt, "400")
        # النقد خرج للعميل: المستحق ارتفع 400 والدفتري 1100 كذلك — نفس
        # الزيادة تمامًا، فلا يبتعد المستحق الفرعي عن 1100 بالاسترداد.
        self.assertEqual(self._gl("1100"), gl_before + Decimal("400"))
        self.assertEqual(customer_outstanding(self.company, self.customer), before + Decimal("400"))
        # الأعمار: متبقي الفاتورة عاد 400 — لا يبقى الفرق بين المستحق
        # الفرعي و1100 مخفيًا خارج التقرير.
        row_after = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"]
        self.assertEqual(row_after, row_before + Decimal("400"))

    def test_refund_of_unallocated_receipt_without_open_invoice_stays_receivable(self):
        # رصيد افتتاحي 300، ثم إيصال 300: لا فاتورة مفتوحة، فالإيصال
        # دفعة مقدمة (1100 دائن 300) والمستحق صفر.
        receipt = self._receipt(amount="300")
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
        self._refund(receipt, "300")
        # النقد خرج: المستحق عاد 300 والدفتري 1100 مدين 300.
        self.assertEqual(self._gl("1100"), Decimal("300"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("300.00"))
