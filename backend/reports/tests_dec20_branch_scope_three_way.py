"""تغطية: كشف حساب فرع + أعمار ذمم فرع + رصيد 1100 للفرع في وجود افتتاحي بلا فرع.

التستات القائمة تغطي عدم تسرّب تحصيل/مرتجع فرع لأعمار فرع آخر، وميزان
الفرع ضد التقارير — لكن مفيش تست بيجمع التلاتة في لحظة واحدة مع رصيد
افتتاحي **على مستوى الشركة (بلا فرع)**. القاعدة: الافتتاحي بلا فرع يظهر
في «كل الفروع» ويغيب عن تقارير الفرع الواحد **بشكل متسق** — لو ظهر في
تقرير وغاب من تاني يبقى ده العيب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import branch_line_q, effective_journal_lines, get_account
from core.models import Branch
from partners.services import create_customer_with_opening
from reports.services import ar_aging, partner_statement
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class BranchScopeThreeWayTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        # رصيد افتتاحي على مستوى الشركة (بلا فرع) — 1,000.
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل مشترك", opening_balance=Decimal("1000")
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SCOPE-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("100"))
        self.invoice = self._invoice("20")  # 2,000 على فرع واحد
        self.assertEqual(self._receipt("500").status_code, 201)

    def _invoice(self, qty):
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _receipt(self, amount):
        return self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.treasury.pk,
                "receipt_date": str(self.today),
                "amount": amount,
                "allocations_input": [{"invoice": self.invoice.pk, "amount": amount}],
            },
            format="json",
        )

    def _statement(self, branch):
        return Decimal(
            str(
                partner_statement(
                    self.company,
                    "customer",
                    self.customer,
                    datetime.date(self.today.year, 1, 1),
                    self.today,
                    branch=branch,
                )["closing_balance"]
            )
        )

    def _aging(self, branch):
        return Decimal(str(ar_aging(self.company, self.today, branch=branch)["total"]))

    def _ledger(self, branch):
        lines = effective_journal_lines(self.company).filter(account__code="1100")
        if branch is not None:
            lines = lines.filter(branch_line_q(branch))
        total = Decimal("0")
        for line in lines:
            total += (line.debit or Decimal("0")) - (line.credit or Decimal("0"))
        return total

    def test_branch_reports_agree_and_exclude_the_company_level_opening(self):
        statement, aging, ledger = self._statement(self.branch), self._aging(self.branch), self._ledger(self.branch)
        # الفاتورة 2,000 والتحصيل 500 على الفرع؛ الافتتاحي 1,000 بلا فرع.
        self.assertEqual(statement, Decimal("1500.00"), "كشف حساب الفرع")
        self.assertEqual(aging, Decimal("1500.00"), "أعمار ذمم الفرع")
        self.assertEqual(ledger, Decimal("1500.00"), "رصيد 1100 لدفتر الفرع")
        self.assertEqual(statement, aging)
        self.assertEqual(aging, ledger)

    def test_company_wide_reports_include_the_opening_and_agree(self):
        statement, aging, ledger = self._statement(None), self._aging(None), self._ledger(None)
        self.assertEqual(statement, Decimal("2500.00"), "كشف حساب كل الفروع")
        self.assertEqual(aging, Decimal("2500.00"), "أعمار كل الفروع")
        self.assertEqual(ledger, Decimal("2500.00"), "رصيد 1100 لكل الفروع")
        self.assertEqual(statement, aging)
        self.assertEqual(aging, ledger)

    def test_other_branch_shows_nothing(self):
        self.assertEqual(self._statement(self.other_branch), Decimal("0.00"))
        self.assertEqual(self._aging(self.other_branch), Decimal("0.00"))
        self.assertEqual(self._ledger(self.other_branch), Decimal("0.00"))
