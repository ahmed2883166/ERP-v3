"""ب40 (بند ٦٩): شيك عميل تصدير لا يترك رصيدًا شبحيًا على 1100.

التقرير قال إن «شيك عميل تصدير يترك −25,000 شبحيًا». السيناريو هنا كامل
بأرقام صريحة: شحنة تصدير ٤٠ × ٢٠$ × ٥٠ = ٤٠٬٠٠٠ جنيه، فاتورة تصدير
مرحّلة على 1100، ثم شيك عميل ٢٥٬٠٠٠ (جنيه، ثم بالدولار) يُودَع ويُحصَّل.
المطلوب: 1100 = ١٥٬٠٠٠ بالقرش بعد التحصيل، لا سالب ولا مبلغ شبحي.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque, deposit_cheque
from foreigntrade.services import create_export_invoice, deliver_export_shipment, receive_export_shipment
from foreigntrade.tests_dec22_ft35_36_40 import ExportPathTests
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice

TODAY = datetime.date(2026, 12, 20)


class ExportCustomerChequeTests(ExportPathTests):
    def _posted_export_invoice(self):
        self._stock()
        shipment = self._export_shipment()
        receive_export_shipment(shipment.pk, company=self.company, actor=self.admin)
        deliver_export_shipment(shipment.pk, company=self.company, actor=self.admin, delivery_date=TODAY)
        invoice = create_export_invoice(shipment.pk, company=self.company, actor=self.admin, invoice_date=TODAY)
        submit_sales_invoice(invoice, user=self.admin)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.admin)
        return invoice

    def _receivable(self):
        return self._balance(get_account(self.company, "1100"))

    def _cheque(self, invoice, **overrides):
        data = {
            "company": self.company,
            "kind": Cheque.Kind.RECEIVED,
            "cheque_number": "CH-EXP-1",
            "bank_name": "بنك التصدير",
            "amount": Decimal("25000"),
            "issue_date": TODAY,
            "due_date": TODAY,
            "customer": self.customer,
            "related_invoice_id": invoice.pk,
            "allocations": [{"invoice": invoice.pk, "amount": "25000"}],
            "treasury_account": self.bank,
            "branch": self.branch,
            "created_by": self.admin,
        }
        data.update(overrides)
        return create_cheque(**data)

    def test_local_currency_cheque_leaves_no_phantom_balance(self):
        invoice = self._posted_export_invoice()
        self.assertEqual(self._receivable(), Decimal("40000.00"))

        cheque = self._cheque(invoice)
        deposit_cheque(cheque, user=self.admin, deposit_date=TODAY)
        clear_cheque(cheque, user=self.admin, clear_date=TODAY, treasury_account=self.bank)

        self.assertEqual(self._receivable(), Decimal("15000.00"))

    def test_foreign_currency_cheque_leaves_no_phantom_balance(self):
        invoice = self._posted_export_invoice()
        cheque = self._cheque(
            invoice,
            currency=self.usd,
            exchange_rate=Decimal("50"),
            amount_fc=Decimal("500"),
        )
        deposit_cheque(cheque, user=self.admin, deposit_date=TODAY)
        clear_cheque(cheque, user=self.admin, clear_date=TODAY, treasury_account=self.bank)

        self.assertEqual(self._receivable(), Decimal("15000.00"))
