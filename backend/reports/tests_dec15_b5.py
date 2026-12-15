"""مراجعة 15/12 — B5: كشف الشريك وإعادة تقييم العملات.

إعادة تقييم عُكس قيدها تبقى حالتها POSTED وقيدها REVERSED (عكس من
شاشة القيود)، فكان الكشف يعرض فرقها كأنه قائم ويخالف رصيد 1100.
والعكس الصريح (reverse_invoice_revaluation) يجب أن يظهر حركة مستقلة
بتاريخ العكس، وإلا اختلف الكشف عن الأستاذ في شهر العكس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, reverse_journal
from core.models import User
from core.services import get_or_create_currency
from currency.models import ExchangeRate, FxInvoiceRevaluation
from currency.services import reverse_invoice_revaluation, revalue_open_invoices
from partners.services import create_customer_with_opening
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from reports.services import partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice


def make_company():
    from currency.tests import make_company as _make

    return _make()


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((r.debit - r.credit for r in rows), Decimal("0"))


class StatementRevaluationReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.day0 = datetime.date.today() - datetime.timedelta(days=10)
        self.customer = create_customer_with_opening(company=self.company, name="عميل دولار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="S1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=5, unit_cost=Decimal("50")
        )
        roles = seed_default_roles(self.company)
        self.approver = User.objects.create_user(
            username="approver", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)
        RolePermission.objects.get_or_create(
            role=roles["accountant"],
            permission=Permission.objects.get(module__code="currency", action="manage"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day0, rate=Decimal("40"))
        self.invoice = self._post_invoice()

    def _post_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(self.day0),
            "currency": self.usd.pk,
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        return SalesInvoice.objects.get(pk=invoice_id)

    def _revalue(self, day, rate):
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day, rate=Decimal(rate))
        revalue_open_invoices(self.company, self.usd, day, user=self.user)
        return FxInvoiceRevaluation.objects.filter(sales_invoice=self.invoice).order_by("-pk").first()

    def _closing(self, date_to):
        result = partner_statement(self.company, "customer", self.customer, self.day0, date_to)
        return Decimal(str(result["closing_balance"]))

    def test_revaluation_reversed_from_journal_screen_disappears_from_statement(self):
        day1 = self.day0 + datetime.timedelta(days=1)
        row = self._revalue(day1, "42")
        self.assertEqual(self._closing(day1), Decimal("4200.00"))
        # عكس من شاشة القيود: حالة الصف تبقى POSTED وقيده REVERSED.
        reverse_journal(row.journal_entry, created_by=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))
        self.assertEqual(self._closing(day1), Decimal("4000.00"))

    def test_explicit_revaluation_reversal_keeps_statement_equal_to_ledger(self):
        day1 = self.day0 + datetime.timedelta(days=1)
        row = self._revalue(day1, "42")
        self.assertEqual(self._closing(day1), Decimal("4200.00"))
        reverse_invoice_revaluation(row.pk, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))
        # الصف يبقى في يومه والعكس يقع في يوم العكس، فإغلاق يوم الصف
        # يُظهر أثر إعادة التقييم، وإغلاق اليوم يعيده لأصله ويطابق الأستاذ.
        self.assertEqual(self._closing(day1), Decimal("4200.00"))
        today = datetime.date.today()
        self.assertEqual(self._closing(today), Decimal("4000.00"))
        self.assertEqual(self._closing(today), gl(self.company, "1100"))
