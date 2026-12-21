"""٢٤١ (الجزء الثاني) — خصم رأس الفاتورة في تقرير الخدمات.

`SalesInvoice.discount_total` مخزَّن بالعملة الأساسية (compute_invoice_totals
يحوّله قبل الحفظ)، والتقرير مكانش بيقراه أصلًا: الإيراد محسوب من
`billed_amount` وحده، ففاتورة إجماليها 100,000 عليها خصم 10,000 كانت تظهر
100,000. الخصم يظهر سطرًا مستقلًا والإجمالي صافٍ، ويُخصم مرة واحدة فقط.
"""

import datetime
from decimal import Decimal

from core.models import Currency
from retail.models import SalesInvoice
from services.models import ServiceOrder
from services.services import service_reports
from services.tests import ServicesBase

D = Decimal


class InvoiceDiscountTests(ServicesBase):
    def _invoice(
        self, number, *, currency=None, exchange_rate=D("1"), subtotal="100000", discount="10000", total="90000"
    ):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=currency,
            exchange_rate=exchange_rate,
            status=SalesInvoice.Status.POSTED,
            subtotal=D(subtotal),
            discount_total=D(discount),
            total=D(total),
        )

    def _order(self, invoice, billed):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title=f"أمر {invoice.number}",
            status=ServiceOrder.Status.INVOICED,
            sales_invoice=invoice,
            amount=D(billed),
            billed_amount=D(billed),
        )

    def test_foreign_currency_discount_is_subtracted_once_without_conversion(self):
        usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", symbol="$")
        invoice = self._invoice("SI-USD-DISC-1", currency=usd, exchange_rate=D("50"))
        self._order(invoice, "100000")

        report = service_reports(company=self.company)
        row = next(r for r in report["invoice_discounts"] if r["invoice"] == invoice.pk)
        # 10,000 بالحرف — لا 500,000 (خصم محوَّل مرتين).
        self.assertEqual(D(row["discount"]), D("-10000.00"))
        self.assertEqual(D(report["invoice_discounts_total"]), D("-10000.00"))
        # الإيراد 100,000 × 50 = 5,000,000 ناقص الخصم مرة واحدة = 4,990,000.
        self.assertEqual(D(report["total_revenue"]), D("4990000.00"))

    def test_discount_on_a_zero_revenue_invoice_is_a_negative_line(self):
        invoice = self._invoice("SI-DISC-2", subtotal="0", discount="10000", total="-10000")
        self._order(invoice, "0")

        report = service_reports(company=self.company)
        row = next(r for r in report["invoice_discounts"] if r["invoice"] == invoice.pk)
        self.assertEqual(D(row["discount"]), D("-10000.00"))
        self.assertEqual(D(report["invoice_discounts_total"]), D("-10000.00"))
        self.assertEqual(D(report["total_revenue"]), D("-10000.00"))
