"""بند 3: استرداد مورد يُسجَّل خارج المستحق.

الاسترداد كان يُقيَّد دائمًا دائنًا على 2000 بسقف إجمالي المرتجع. لكن:
- مرتجع فاتورة عليها خصم منبع يخفّض المستحق بالصافي (جزء الخصم على 2130)،
  فاسترداد الإجمالي يقبض خصمًا لم يُدفع للمورّد.
- مرتجع على فاتورة غير مسددة يُصفّر المستحق، فاسترداد بعده يُدخل 2000 في
  الجانب المدين بلا مقابل — أي استرداد خارج المستحق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from retail.models import Product
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة الاسترداد")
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


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class SupplierRefundCeilingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SUP-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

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

    def _posted_invoice(self, wht_rate):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "wht_rate": wht_rate,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _pay_supplier(self, invoice, amount):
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
        return resp.data

    def _posted_return(self, invoice):
        body = {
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
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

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

    def test_refund_after_paid_invoice_return_clears_payable(self):
        invoice = self._posted_invoice("3")
        # سداد الصافي بعد خصم المنبع (1140 − 30 = 1110).
        self._pay_supplier(invoice, "1110")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))
        purchase_return = self._posted_return(invoice)
        # المرتجع يفتح رصيدًا مدينًا 1110 للمورّد (نستحق عليه).
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("1110.00"))
        # استرداد أعلى من الرصيد المدين مرفوض.
        with self.assertRaisesMessage(ValueError, "المسترد"):
            self._refund(purchase_return, "1140")
        self._refund(purchase_return, "1110")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))
