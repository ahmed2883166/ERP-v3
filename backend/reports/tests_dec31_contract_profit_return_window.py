"""ربحية العقد الخدمي: المرتجع في دورته هو، لا في دورة فاتورته.

المرتجعات كانت تُبنى من فواتير الفترة وحدها: مرتجع فبراير على فاتورة
يناير كان يختفي من تقرير فبراير تمامًا (إيراد ٠ ومرتجعات ٠)، وكان —
بلا حد أدنى — يخصم من إيراد يناير بدل دورته. الصح: الفواتير بالفترة،
والمرتجعات بتاريخ المرتجع، والمرتجع يخصم بعملة فاتورته.
"""

import datetime
from decimal import Decimal

from partners.models import Customer
from reports.services import service_contract_profitability
from retail.models import SalesInvoice, SalesReturn
from services.models import ServiceBillingCycle, ServiceContract
from services.tests import ServicesBase

D = Decimal
JAN_FROM = datetime.date(2027, 1, 1)
JAN_TO = datetime.date(2027, 1, 31)


class ContractProfitReturnWindowTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.customer = Customer.objects.create(company=self.company, name="عميل عقود")
        self.contract = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد صيانة",
            price=D("12000"),
            start_date=JAN_FROM,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SVC-W1",
            invoice_date=datetime.date(2027, 1, 10),
            status=SalesInvoice.Status.POSTED,
            currency=self.company.currency,
            exchange_rate=D("1"),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        self.invoice.subtotal = D("10000")
        self.invoice.discount_total = D("0")
        self.invoice.save(update_fields=["subtotal", "discount_total"])
        ServiceBillingCycle.objects.create(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            period_start=JAN_FROM,
            period_end=JAN_TO,
            invoice_date=self.invoice.invoice_date,
            amount=D("10000"),
            sales_invoice=self.invoice,
        )
        # مرتجع على فاتورة يناير لكن بتاريخ فبراير: يخصم من إيراد فبراير.
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            number="SR-W1",
            return_date=datetime.date(2027, 2, 5),
            status=SalesReturn.Status.POSTED,
            subtotal=D("2000"),
            discount_total=D("0"),
            total=D("2000"),
        )

    def _row(self, report):
        return next(item for item in report["rows"] if item["contract_id"] == self.contract.pk)

    def test_return_after_the_period_does_not_reduce_its_revenue(self):
        report = service_contract_profitability(self.company, JAN_FROM, JAN_TO)
        row = self._row(report)
        self.assertEqual(D(row["revenue"]), D("10000"))
        self.assertEqual(D(row["returns"]), D("0"))
        self.assertEqual(D(row["profit"]), D("10000"))

    def test_return_on_an_earlier_invoice_shows_in_its_own_period(self):
        feb_from = datetime.date(2027, 2, 1)
        feb_to = datetime.date(2027, 2, 28)

        february = self._row(service_contract_profitability(self.company, feb_from, feb_to))

        # الإيراد في الصف صافٍ بعد المرتجعات: لا فواتير في فبراير، ومرتجع ٢٠٠٠ ⇒ −٢٠٠٠.
        self.assertEqual(D(february["revenue"]), D("-2000"), "فاتورة يناير ليست إيراد فبراير")
        self.assertEqual(D(february["returns"]), D("2000"), "المرتجع يظهر في دورته هو")
        self.assertEqual(D(february["profit"]), D("-2000"), "الربح = إيراد الفترة − مرتجعاتها")
