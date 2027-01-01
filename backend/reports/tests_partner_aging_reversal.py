"""أعمار الذمم تاريخيًا: الإيصال والمرتجع المعكوسان يخصمان قبل تاريخ العكس.

فاتورة بيع 10,000 (يناير) + إيصال 4,000 (فبراير) + عكس لاحقًا: ذمم
فبراير 6,000 = رصيد 1100، ومن تاريخ العكس تعود 10,000. ونفس المنطق
لمرتجع مورّد معكوس في أعمار الذمم الدائنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart, trial_balance
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_return
from retail.models import CustomerReceipt, Product, Stock
from retail.tests import make_approver, submit_and_approve_invoice
from retail.services import reverse_customer_receipt
from treasury.models import TreasuryAccount

from .services import ap_aging, ar_aging


def _gl(company, code, as_of):
    rows = trial_balance(company, date_to=as_of)["rows"]
    for row in rows:
        if row["code"] == code:
            return Decimal(str(row["debit"] or 0)) - Decimal(str(row["credit"] or 0))
    return Decimal("0")


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class PartnerAgingReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-aging-rev", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.approver = make_approver(self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SKU-AGING",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("1000"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _customer(self, name="عميل عكس"):
        return create_customer_with_opening(company=self.company, name=name, opening_balance=0)

    def test_reversed_receipt_keeps_receivables_before_reversal(self):
        customer = self._customer()
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": "2026-01-05",
                "lines": [{"product": self.product.pk, "quantity": "100", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": "2026-02-10",
                "amount": "4000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        receipt = CustomerReceipt.objects.get(pk=resp.data["id"])
        reverse_customer_receipt(receipt, created_by=self.user)
        receipt.refresh_from_db()
        reversal_date = receipt.reversal_entry.entry_date
        before = datetime.date(2026, 2, 28)
        after = datetime.date(2026, 12, 31)

        # قبل العكس: الإيصال فعّال، وذمم فبراير تطابق رصيد 1100.
        self.assertEqual(Decimal(ar_aging(self.company, before)["total"]), Decimal("6000.00"))
        self.assertEqual(_gl(self.company, "1100", before), Decimal("6000.00"))

        # من تاريخ العكس: تعود الذمة 10,000 وتطابق الأستاذ.
        self.assertEqual(Decimal(ar_aging(self.company, after)["total"]), Decimal("10000.00"))
        self.assertEqual(_gl(self.company, "1100", after), Decimal("10000.00"))

        # الكشف الممتد يحكي القصة: فاتورة ثم إيصال ثم عكسه.
        from .services import partner_statement

        statement = partner_statement(self.company, "customer", customer, datetime.date(2026, 1, 1), after)
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("10000.00"))
        self.assertEqual(
            [line["doc_type"] for line in statement["lines"]],
            ["فاتورة مبيعات", "إيصال تحصيل", "عكس إيصال تحصيل"],
        )
        self.assertEqual(receipt.status, CustomerReceipt.Status.REVERSED)
        self.assertLess(reversal_date, after)

    def test_reversed_purchase_return_keeps_payables_before_reversal(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد مرتجع", opening_balance=0)
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": "2026-01-05",
                "lines": [{"product": self.product.pk, "quantity": "100", "unit_cost": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        line = invoice.lines.first()
        self.assertEqual(_gl(self.company, "2000", datetime.date(2026, 1, 31)), Decimal("-10000.00"))

        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_invoice=invoice,
            number="PR-RET-1",
            return_date=datetime.date(2026, 2, 10),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("20"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(ret, user=self.user)
        from purchasing.services import reverse_purchase_return

        reverse_purchase_return(ret, user=self.user)
        ret.refresh_from_db()
        from accounting.models import JournalEntry

        reversal_entry = JournalEntry.objects.filter(reversal_of=ret.journal_entry).first()
        reversal_date = reversal_entry.entry_date if reversal_entry else None
        self.assertIsNotNone(reversal_date)
        before = datetime.date(2026, 2, 28)

        # قبل العكس: المرتجع 2,000 خصم من الذمة، وأعمار فبراير 8,000 = 2000.
        self.assertEqual(Decimal(ap_aging(self.company, before)["total"]), Decimal("8000.00"))
        self.assertEqual(_gl(self.company, "2000", before), Decimal("-8000.00"))

        # بعد العكس: الذمة تعود 10,000 وتطابق الأستاذ.
        after = datetime.date(2026, 12, 31)
        self.assertEqual(Decimal(ap_aging(self.company, after)["total"]), Decimal("10000.00"))
        self.assertEqual(_gl(self.company, "2000", after), Decimal("-10000.00"))
        self.assertLess(reversal_date, after)
