"""أعمار العملاء: إيصال صار دفعة مقدمة ثم استُهلك على فاتورة (بند ٩ متوسط).

مراجعة ٢٦ ديسمبر (موديول السيارات/البيع، والإصلاح في `reports/services.py`
و`retail/services.py`): إيصال قبض 100,000 بلا فاتورة تُحوَّل زيادته إلى دفعة
مقدمة على 2140، ثم بيع آجل 100,000 استهلكها بالتخصيص. الدفتر صفر: 1100 = 0
و2140 = 0. لكن نقد الإيصال كان يظل في مجمع الإيصالات بعد أن سُدّدت الفاتورة
بتخصيص المقدمة، فيُخصم المبلغ مرتين ويظهر للعميل `total=0` و
`advances=100,000` و`net_total=−100,000` — صافٍ سالب وهمي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import ar_aging
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import (
    approve_sales_invoice,
    create_customer_receipt,
    post_sales_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount


class ArAgingConsumedAdvanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل مقدمة", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("300000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="AR-ADV-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5000"))
        self.today = datetime.date.today()

    def _receipt(self, amount):
        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            receipt_date=self.today,
            manual_allocations=True,
            created_by=self.user,
        )

    def _invoice(self, qty="1000", price="100", number="INV-ADV"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _row(self, payload):
        return next((c for c in payload["customers"] if c["customer_id"] == self.customer.pk), None)

    def test_advance_consumed_by_invoice_leaves_no_negative_net(self):
        self._receipt("100000")
        self._invoice()

        payload = ar_aging(self.company, self.today)
        row = self._row(payload)
        if row is not None:  # لا صف لعميل لا ذمة عليه ولا مقدم — والغياب نفسه صحيح
            self.assertEqual(Decimal(row["total"]), Decimal("0.00"), "الفاتورة مسدَّدة بالمقدمة")
            self.assertEqual(Decimal(row["advances"]), Decimal("0.00"), "المقدمة استُهلكت فلا تظهر مقدمًا")
            self.assertEqual(Decimal(row["net_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["advances"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["net_total"]), Decimal("0.00"), "صافي 1100 صفر")
        self.assertEqual(Decimal(payload["ledger_advance_balance_2140"]), Decimal("0.00"))

    def test_unconsumed_advance_shows_only_as_ledger_2140(self):
        self._receipt("40000")

        payload = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(payload["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["advances"]), Decimal("0.00"), "المقدمة التزام 2140 لا ذمة 1100")
        self.assertEqual(Decimal(payload["net_total"]), Decimal("0.00"))
        self.assertEqual(
            Decimal(payload["ledger_advance_balance_2140"]),
            Decimal("40000.00"),
            "المقدمة غير المستهلكة تظهر في رصيد 2140 الدفتري",
        )
        row = self._row(payload)
        self.assertIsNotNone(row, "عميل له مقدمة يبقى ظاهرًا في الأعمار")
        self.assertEqual(Decimal(row["advance_2140"]), Decimal("40000.00"), "عمود مقدم 2140 لكل عميل")
        self.assertEqual(Decimal(row["total"]), Decimal("0.00"), "المقدمة لا تُحسب ذمة")
        self.assertEqual(Decimal(payload["advance_2140_total"]), Decimal("40000.00"))

    def test_receipt_settled_by_invoice_stays_clean(self):
        self._receipt("60000")
        self._invoice(qty="600", price="100", number="INV-PLAIN")

        payload = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(payload["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["advances"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["net_total"]), Decimal("0.00"))
