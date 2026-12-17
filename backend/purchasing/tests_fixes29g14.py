"""عكس استهلاك دفعة مقدمة: المسار الصحيح يزامن الكشف والأستاذ، وشاشة اليومية ممنوعة.

عكس قيد الاستهلاك من شاشة القيود مرفوض بقصد: يعكس القيد وحده ويترك فرق
العملة المحقق وإعادة التصنيف المرتبطين به معلّقين. المسار الصحيح هو عكس
الاستهلاك نفسه (reverse_supplier_advance_consumption) أو عكس الفاتورة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, SupplierAdvance
from purchasing.services import (
    create_supplier_advance,
    reverse_supplier_advance_consumption,
    supplier_outstanding,
)
from purchasing.tests import make_company
from reports.services import partner_statement
from retail.models import Product
from treasury.models import TreasuryAccount


class AdvanceConsumptionJournalReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
            opening_balance=Decimal("20000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV14",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl2000(self):
        agg = JournalLine.objects.filter(entry__company=self.company, account__code="2000").aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    def test_journal_screen_reversal_blocked_and_consumption_reversal_restores_statement_and_advance(self):
        advance = create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal("2000"),
            advance_date=self.today,
            user=self.user,
        )
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": "200", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        consumption = invoice.advance_consumptions.get()
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("8000"))
        self.assertEqual(self._gl2000(), Decimal("8000"))

        # شاشة اليومية ممنوعة بقصد: عكس القيد وحده يترك فرق العملة المحقق
        # وإعادة التصنيف معلّقين، فيُرفض ويُوجَّه لمسار المستند.
        resp = self.client.post(f"/api/accounting/journals/{consumption.journal_entry_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        consumption.refresh_from_db()
        self.assertFalse(consumption.reversed)
        self.assertEqual(self._gl2000(), Decimal("8000"))

        # المسار الصحيح: عكس الاستهلاك نفسه — يزامن السلفة والكشف والأستاذ.
        reverse_supplier_advance_consumption(consumption, user=self.user)

        consumption.refresh_from_db()
        advance.refresh_from_db()
        self.assertTrue(consumption.reversed)
        self.assertEqual(advance.consumed_amount, Decimal("0"))
        self.assertEqual(advance.status, SupplierAdvance.Status.OPEN)
        self.assertEqual(self._gl2000(), Decimal("10000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000"))
        stmt = partner_statement(self.company, "supplier", self.supplier, self.today, self.today)
        self.assertEqual(stmt["closing_balance"], "10000.00")
        self.assertEqual(stmt["advance_closing_balance"], "2000.00")
