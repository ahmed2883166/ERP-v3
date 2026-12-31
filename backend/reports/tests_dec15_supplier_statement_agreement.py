"""كشف المورد = المستحق = رصيد 2000 على نفس الحركات.

فاتورة + دفعة + مرتجع + استرداد نقدي مرحّل: الاسترداد قيده دائن 2000
فيرفع المستحق، وكان غائبًا عن الكشف فيختلف الكشف عن المستحق والدفتر.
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
from purchasing.services import supplier_outstanding
from reports.services import partner_statement
from retail.models import Product
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة كشف المورد")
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


class SupplierStatementAgreementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="ST-1", purchase_price=Decimal("1000"), sale_price=Decimal("1500")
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

    def _gl(self):
        lines = effective_journal_lines(self.company).filter(account__code="2000")
        credit = sum((line.credit for line in lines), Decimal("0"))
        debit = sum((line.debit for line in lines), Decimal("0"))
        return (credit - debit).quantize(Decimal("0.01"))

    def _assert_three_agree(self):
        statement = partner_statement(self.company, "supplier", self.supplier, self.today, self.today)
        closing = Decimal(statement["closing_balance"])
        outstanding = supplier_outstanding(self.company, self.supplier)
        self.assertEqual(closing, outstanding, "الكشف يجب أن يطابق خدمة المستحق")
        self.assertEqual(closing, self._gl(), "والاثنان يطابقان رصيد 2000 في الدفتر")
        return closing

    def test_statement_matches_outstanding_and_ledger_after_a_supplier_refund(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/purchasing/invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._assert_three_agree(), Decimal("1140.00"))

        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "amount": "1140",
                "allocations_input": [{"invoice": invoice.pk, "amount": "1140"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._assert_three_agree(), Decimal("0.00"))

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
        purchase_return = PurchaseReturn.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/purchasing/returns/{purchase_return.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._assert_three_agree(), Decimal("-1140.00"))

        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=self.today,
            amount=Decimal("600"),
        )
        post_supplier_refund(refund, user=self.user)
        # الاسترداد 600 دائن 2000: المستحق يصير -540، والكشف يطابقه.
        self.assertEqual(self._assert_three_agree(), Decimal("-540.00"))
