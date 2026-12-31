"""أعمار العملاء: عمود مقدمات 2140 بتاريخ التقرير لا بأرصدة الدفعة الجارية.

العيب (بلاغ المالك، ٣١ ديسمبر): `ar_aging` كان يختار الدفعات المقدمة بتاريخها
(`advance_date__lte=as_of_date`) ثم يخصم منها `recognized_amount` و
`allocated_amount` و `refunded_amount` كما هي الآن. وهي ترصيد تراكمي بلا
تاريخ: تخصيص أكتوبر كان يُخصم من تقرير سبتمبر فيظهر 60,000 بدل 100,000،
وأي اعتراف أو رد لاحق يتسرّب إلى الفترة السابقة — والعمود لا يطابق رصيد
2140 في الدفتر وقت التقرير.

الإصلاح: الاستهلاك يُقاس بالحركات المؤرخة (اعتراف/تخصيص/رد) حتى تاريخ
التقرير، والعكس بتاريخ قيده (قلبات سلسلة العكس) — نفس قاعدة الدفتر.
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
    allocate_customer_advance,
    approve_sales_invoice,
    create_customer_advance,
    post_sales_invoice,
    reverse_customer_advance,
    reverse_customer_advance_allocation,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount

SEPTEMBER_END = datetime.date(2026, 9, 30)
OCTOBER_END = datetime.date(2026, 10, 31)
NOVEMBER_END = datetime.date(2026, 11, 30)


class ArAgingAdvanceAsOfTests(TestCase):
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
            sku="AR-ADV-ASOF-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5000"))

    def _advance(self, amount="100000", advance_date=datetime.date(2026, 9, 10)):
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=advance_date,
            created_by=self.user,
        )
        # التخصيص التلقائي عند ترحيل الفاتورة يستهلك الدفعة كلها، والتقرير
        # هنا يقيس تخصيصًا يدويًا بتاريخ لاحق — فيُقفل التلقائي.
        advance.lock_auto_allocation = True
        advance.save(update_fields=["lock_auto_allocation"])
        return advance

    def _invoice(self, number="INV-ADV-ASOF", invoice_date=datetime.date(2026, 10, 5), qty="1000", price="100"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=invoice_date,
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

    def _advance_2140(self, as_of_date):
        payload = ar_aging(self.company, as_of_date)
        row = next((c for c in payload["customers"] if c["customer_id"] == self.customer.pk), None)
        return Decimal(str(row["advance_2140"])) if row else Decimal("0")

    def test_october_allocation_does_not_leak_into_september_report(self):
        advance = self._advance()
        invoice = self._invoice()
        allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("40000"), allocation_date=datetime.date(2026, 10, 10)
        )

        self.assertEqual(
            self._advance_2140(SEPTEMBER_END), Decimal("100000.00"), "تقرير سبتمبر يسبق التخصيص: الرصيد كامل"
        )
        self.assertEqual(self._advance_2140(OCTOBER_END), Decimal("60000.00"), "تقرير أكتوبر بعد تخصيص 40,000")

    def test_reversal_after_report_date_stays_consumed_in_that_report(self):
        advance = self._advance()
        invoice = self._invoice()
        allocation = allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("40000"), allocation_date=datetime.date(2026, 10, 10)
        )
        reverse_customer_advance_allocation(allocation, created_by=self.user, entry_date=datetime.date(2026, 11, 5))

        self.assertEqual(
            self._advance_2140(OCTOBER_END),
            Decimal("60000.00"),
            "عكس التخصيص في نوفمبر لا يعيد الرصيد إلى تقرير أكتوبر",
        )
        self.assertEqual(self._advance_2140(NOVEMBER_END), Decimal("100000.00"), "بعد العكس يعود الالتزام كاملًا")

    def test_advance_reversed_after_report_date_stays_in_that_report(self):
        self._advance()
        extra = self._advance(amount="50000", advance_date=datetime.date(2026, 9, 12))
        reverse_customer_advance(extra, created_by=self.user, entry_date=datetime.date(2026, 11, 5))

        self.assertEqual(
            self._advance_2140(SEPTEMBER_END),
            Decimal("150000.00"),
            "الدفعة المعكوسة في نوفمبر كانت قائمة في سبتمبر — الحالة الجارية لا تمحوها من تقرير قديم",
        )
        self.assertEqual(self._advance_2140(NOVEMBER_END), Decimal("100000.00"), "بعد عكسها يسقط التزامها")
