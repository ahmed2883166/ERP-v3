"""٢٤١ — بنود الخدمة المرنة بعملة الفاتورة تُجمع في تقرير الخدمات بعملتها الأساسية.

`SalesInvoiceAdjustment.amount` بعملة الفاتورة، وتقرير الخدمات بالعملة
الأساسية. جمع البنود خامًا كان يُدخل بند 100 دولار كأنه 100 جنيه، فيقل
إيراد التقرير عن الدفتر بمقدار فرق العملة.
"""

import datetime
from decimal import Decimal


from accounting.services import get_account
from core.models import Currency
from retail.models import SalesInvoice, SalesInvoiceAdjustment, SalesInvoiceAdjustmentItem
from services.models import ServiceOrder
from services.services import service_reports
from services.tests import ServicesBase

D = Decimal


class ServiceAdjustmentCurrencyTests(ServicesBase):
    def test_foreign_currency_adjustment_is_converted_before_summing(self):
        usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", symbol="$")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-USD-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=usd,
            exchange_rate=D("50"),
            status=SalesInvoice.Status.POSTED,
        )
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر خدمة مفوتر",
            status=ServiceOrder.Status.INVOICED,
            sales_invoice=invoice,
            amount=D("0"),
            billed_amount=D("0"),
        )
        item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="بند مرن",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.FIXED,
            value=D("100"),
            account=get_account(self.company, "4200"),
        )
        SalesInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name="بند مرن",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            amount=D("100"),
            account=get_account(self.company, "4200"),
        )

        report = service_reports(company=self.company)
        row = next(r for r in report["invoice_adjustments"] if r["invoice"] == invoice.pk)
        # 100 دولار × 50 = 5,000 — لا 100.
        self.assertEqual(D(row["net"]), D("5000.00"))
