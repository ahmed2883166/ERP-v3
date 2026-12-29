"""كشف الطرف: الفاتورة المختلطة تظهر كسطرين متقابلين كالنقدية.

العيب: «الفواتير النقدية» في الكشف تُقرأ بفلتر
`payment_method__in=(CASH, BANK)`، فالفواتير المختلطة (نقدي + بنكي، وكلها
مسدَّدة فورًا ولا تمسّ 1100) تسقط من الكشف تمامًا: عميل كل مبيعاته مختلطة
يظهر بلا حركة، وإجماليات الكشف أقل من مبيعاته.

الإصلاح: المختلط يدخل القائمة نفسها — سطران متقابلان صافيهما صفر، خارج
إجمالي حركة الحساب، كالنقدي بالحرف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from reports.services import partners_movements
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesPayment
from retail.services import post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PartyStatementMixedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.day = datetime.date.today() - datetime.timedelta(days=10)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة دفع مختلط",
            sku="MIX-STMT-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("5000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("5000"),
        )
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل مختلط", opening_balance=Decimal("0")
        )

    def _mixed_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="MIX-STMT-1",
            invoice_date=self.day,
            payment_method=SalesInvoice.PaymentMethod.MIXED,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("100"),
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.bank,
            method=SalesPayment.Method.BANK,
            amount=Decimal("50"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_mixed_invoice_appears_with_paired_rows(self):
        self._mixed_invoice()
        payload = partners_movements(self.company, None, datetime.date.today())
        rows = [
            row
            for row in payload["rows"]
            if row["partner_id"] == self.customer.pk and row["partner_type"] == "customer"
        ]
        self.assertEqual(
            [row["doc_type"] for row in rows],
            ["فاتورة مبيعات نقدية", "سداد فوري للفاتورة النقدية"],
        )
        self.assertTrue(all(row["is_cash_sale"] for row in rows))
        self.assertEqual(Decimal(rows[0]["debit"]), Decimal("150.00"))
        self.assertEqual(Decimal(rows[1]["credit"]), Decimal("150.00"))
        # صافي أثر السطرين على الذمة صفر — لا يمسّ 1100.
        self.assertEqual(sum(Decimal(row["debit"]) - Decimal(row["credit"]) for row in rows), Decimal("0"))

    def test_mixed_rows_stay_out_of_period_totals(self):
        self._mixed_invoice()
        payload = partners_movements(self.company, None, datetime.date.today())
        ledger_rows = [row for row in payload["rows"] if not row["is_opening"] and not row["is_cash_sale"]]
        self.assertEqual(Decimal(payload["totals"]["debit"]), sum(Decimal(row["debit"]) for row in ledger_rows))
        self.assertEqual(Decimal(payload["totals"]["credit"]), sum(Decimal(row["credit"]) for row in ledger_rows))
