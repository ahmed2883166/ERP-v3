"""مراجعة 2026-12-13 — القسم الأول، البند 14:
استرداد مورّد لا يدخل المستحق (المستحق الفرعي أعلى من 2000).

الاسترداد المرحّل يخفّض 2000 نقدًا راجعًا، لكن supplier_outstanding كان
يحسب من الفواتير والمرتجعات والمدفوعات فقط، فيبقى الفرق قائمًا حتى
يخالف المستحق الفرعي رصيد المورد في الدفتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import supplier_outstanding
from retail.models import Product
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة الاسترداد والمستحق")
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


def gl_2000(company):
    lines = effective_journal_lines(company).filter(account=get_account(company, "2000"))
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return (credit - debit).quantize(Decimal("0.01"))


class SupplierRefundOutstandingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="REF-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            tax_rate=Decimal("14"),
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
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.today = datetime.date(2026, 12, 1)

    def _posted_invoice(self, wht_rate="0"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "wht_rate": wht_rate,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=resp.data["id"])

    def _pay(self, invoice, amount):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _posted_return(self, invoice):
        resp = self.client.post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_invoice": invoice.pk,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": "1",
                        "unit_cost": "1000",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=resp.data["id"])

    def _refund(self, purchase_return, amount):
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=self.today,
            amount=Decimal(amount),
        )
        return post_supplier_refund(refund, user=self.user)

    def test_refund_keeps_subledger_equal_to_ledger(self):
        invoice = self._posted_invoice()
        self._pay(invoice, "1140")
        self.assertEqual(gl_2000(self.company), Decimal("0.00"))
        purchase_return = self._posted_return(invoice)
        # المرتجع يفتح رصيدًا مدينًا (نستحق على المورّد) 1,140.
        self.assertEqual(gl_2000(self.company), Decimal("-1140.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("-1140.00"))

        self._refund(purchase_return, "1140")
        self.assertEqual(gl_2000(self.company), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_partial_refund_matches_ledger(self):
        invoice = self._posted_invoice()
        self._pay(invoice, "1140")
        purchase_return = self._posted_return(invoice)
        self._refund(purchase_return, "400")
        self.assertEqual(gl_2000(self.company), Decimal("-740.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("-740.00"))
