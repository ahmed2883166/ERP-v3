"""دفعة 10 — A3: استرداد نقدي من مورّد فاتورته لم تُدفع.

المرتجع يخفّض 2000 بقيمة ما أرجعناه، فإن كانت الفاتورة لم تُسدد بعد
فلا رصيد مدين للمورّد: قبض نقد منه يعيد فتح ذمة دائنة لم يسددها،
ويُخرِج نقدًا مقابل لا شيء. الاسترداد يُسمح فقط بما يزيد على
الرصيد المدين القائم فعليًا في حساب المورّد (2000).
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
from purchasing.services import post_purchase_invoice, post_purchase_return, supplier_outstanding
from retail.models import Product
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة استرداد المورّد غير المدفوع")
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


class SupplierRefundUnpaidInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A3-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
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
            amount=Decimal("10000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.today = datetime.date(2026, 12, 1)

    def _posted_invoice(self, qty="10", unit_cost="100"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-A3-1",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _posted_return(self, invoice, qty="4"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-A3-1",
            return_date=self.today,
        )
        pr.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal(qty),
            unit_cost=invoice.lines.first().unit_cost,
            tax_rate=Decimal("0"),
        )
        return post_purchase_return(pr, user=self.user)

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

    def _cash_balance(self):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, "1000"))
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def test_refund_refused_while_invoice_still_payable(self):
        invoice = self._posted_invoice()
        purchase_return = self._posted_return(invoice)
        # الفاتورة 1000 دائنة، المرتجع 400 مدينة → ما زلنا مدينين له بـ600.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("600.00"))
        before_cash = self._cash_balance()
        with self.assertRaises(ValueError):
            self._refund(purchase_return, "400")
        # لا قبض نقد ولا خصم إضافي على 2000.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("600.00"))
        self.assertEqual(self._cash_balance(), before_cash)

    def test_refund_allowed_up_to_debit_balance_only(self):
        invoice = self._posted_invoice()
        # سداد 700 من 1000: يبقى 300 دائنة.
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": "700",
                "allocations_input": [{"invoice": invoice.pk, "amount": "700"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        purchase_return = self._posted_return(invoice)
        # 300 دائنة − 400 مدينة = 100 مدينة: أقصى استرداد 100.
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("-100.00"))
        with self.assertRaises(ValueError):
            self._refund(purchase_return, "400")
        self._refund(purchase_return, "100")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
