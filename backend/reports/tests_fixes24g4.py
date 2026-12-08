"""fixes24 G4: افتتاحي الخزينة في الدفاتر، تاريخ فاتورة البيع،
التحليلي بعد الإقفال، وافتتاحي الميزان المخزّن."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountPeriodBalance
from accounting.services import _stored_trial_balance, get_account, post_journal, trial_balance
from partners.services import create_customer_with_opening
from reports.services import analytical_expenses
from retail.models import Product, SalesOrder, SalesOrderLine
from retail.services import convert_order_to_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening, treasury_reconciliation


class Fixes24G4Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year

    def _post(self, entry_date, debit_code, credit_code, amount, source_type=""):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="اختبار",
            lines=[
                {"account": get_account(self.company, debit_code), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, credit_code), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            source_type=source_type,
            confirm_negative_treasury=True,
        )

    def test_treasury_opening_enters_books_once(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("200000"),
            current_balance=Decimal("200000"),
        )
        entry = post_treasury_opening(cash, user=self.user, entry_date=datetime.date(self.year, 1, 1))
        self.assertIsNotNone(entry)
        self.assertIsNone(post_treasury_opening(cash, user=self.user))
        tb = trial_balance(
            self.company, date_from=datetime.date(self.year, 1, 1), date_to=datetime.date(self.year, 1, 31)
        )
        row = next(r for r in tb["rows"] if r["code"] == "1000")
        self.assertEqual(Decimal(row["balance"]), Decimal("200000"))
        rec = treasury_reconciliation(self.company)[0]
        self.assertEqual(Decimal(rec["gl_balance"]), Decimal("200000"))
        self.assertTrue(rec["reconciled"], rec)

    def test_sales_invoice_uses_order_date(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company, sku="G4-1", name="صنف", sale_price=Decimal("100"), tax_rate=Decimal("0")
        )
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SO-G4",
            order_date=datetime.date(2027, 2, 1),
            status=SalesOrder.Status.CONFIRMED,
        )
        SalesOrderLine.objects.create(order=order, product=product, quantity=Decimal("1"), unit_price=Decimal("100"))
        invoice = convert_order_to_invoice(order, created_by=self.user)
        self.assertEqual(invoice.invoice_date, datetime.date(2027, 2, 1))

    def test_analytical_expenses_survive_closing(self):
        self._post(datetime.date(self.year, 6, 1), "6200", "1000", "77250")
        self._post(datetime.date(self.year, 12, 31), "3200", "6200", "77250", source_type="closing")
        result = analytical_expenses(self.company, datetime.date(self.year, 1, 1), datetime.date(self.year, 12, 31))
        self.assertEqual(Decimal(result["grand_total"]), Decimal("77250"))

    def test_stored_trial_opening_when_first_month_empty(self):
        self._post(datetime.date(self.year, 1, 10), "1000", "4000", "500")
        self._post(datetime.date(self.year, 3, 10), "6000", "1000", "200")
        # فبراير بلا حركة: احذف صفوفه المخزّنة محاكاةً لشهر فارغ.
        AccountPeriodBalance.objects.filter(company=self.company, year=self.year, month=2).delete()
        stored = _stored_trial_balance(
            self.company, date_from=datetime.date(self.year, 2, 1), date_to=datetime.date(self.year, 3, 31)
        )
        self.assertIsNotNone(stored)
        cash = next(r for r in stored["rows"] if r["code"] == "1000")
        self.assertEqual(Decimal(cash["balance"]), Decimal("300"))
