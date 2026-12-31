"""عكس مرتجع مورّد بعد استرداد نقدي مرحّل — مستحق مكرر.

فاتورة 100,000 مدفوعة → مرتجع كامل 100,000 (2000 يصير مدينًا 100,000) →
استرداد نقدي 100,000 (2000 يرجع صفرًا) → عكس المرتجع. العكس وحده يعيد
قيد المرتجع فيصير 2000 دائنًا 100,000 لمورّد استُردّ منه فعلًا — مستحق
مكرر. الحارس: لا عكس لمرتجع عليه استرداد مرحّل؛ يُعكس الاسترداد أولًا.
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
from purchasing.services import reverse_purchase_return
from retail.models import Product
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

DAY = datetime.date(2026, 6, 1)


def make_company():
    company = create_company_with_setup(name="شركة عكس المرتجع")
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


class ReverseReturnAfterRefundTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RF-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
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
            amount=Decimal("200000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _posted_invoice(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(DAY),
                "lines": [{"product": self.product.pk, "quantity": "1000", "unit_cost": "100", "tax_rate": "0"}],
            },
            format="json",
        )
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
                "payment_date": str(DAY),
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
                "return_date": str(DAY),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": "1000",
                        "unit_cost": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

    def _posted_refund(self, purchase_return, amount):
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=DAY,
            amount=Decimal(amount),
        )
        return post_supplier_refund(refund, user=self.user)

    def test_reversing_a_return_after_a_posted_refund_is_refused(self):
        invoice = self._posted_invoice()
        self._pay_supplier(invoice, "100000")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))

        purchase_return = self._posted_return(invoice)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("100000.00"))

        self._posted_refund(purchase_return, "100000")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))

        with self.assertRaisesMessage(ValueError, "استرداد"):
            reverse_purchase_return(purchase_return, user=self.user)

        # لا أثر للعكس: المرتجع ما زال مرحّلًا والذمة صفر.
        purchase_return.refresh_from_db()
        self.assertEqual(purchase_return.status, PurchaseReturn.Status.POSTED)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))

    def test_reversing_a_return_without_refund_still_passes(self):
        invoice = self._posted_invoice()
        self._pay_supplier(invoice, "100000")
        purchase_return = self._posted_return(invoice)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("100000.00"))

        reverse_purchase_return(purchase_return, user=self.user)

        purchase_return.refresh_from_db()
        self.assertEqual(purchase_return.status, PurchaseReturn.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))
