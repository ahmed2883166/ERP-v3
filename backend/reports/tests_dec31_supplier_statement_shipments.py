"""كشف المورد يشمل حركات استلام شحنات الاستيراد (٣١ ديسمبر).

ذمة الشحنة تُفتح على 2000 بقيد الاستلام، وأعمار الموردين تقرأها، لكن كشف
المورد كان يبني حركاته من فواتير الشراء والمرتجعات والدفعات فقط — فكشف
مورّد ذمته كلها شحنات يقرأ رصيدًا صفرًا ولا يطابق 2000، ولا يُظهر مصدر
الالتزام.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import supplier_control_account
from foreigntrade.services import receive_shipment, shipment_supplier_liabilities
from foreigntrade.tests import TradeBase
from reports.services import partner_statement


class SupplierStatementShipmentsTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()

    def _received_shipment(self):
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="50")
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def _ledger_2000(self):
        lines = JournalLine.objects.filter(entry__company=self.company, account=supplier_control_account(self.company))
        return sum((line.credit - line.debit for line in lines), Decimal("0"))

    def test_statement_shows_the_shipment_receipt_and_matches_2000(self):
        self._received_shipment()
        liability = sum(
            (Decimal(str(row["remaining"])) for row in shipment_supplier_liabilities(self.company)),
            Decimal("0"),
        )
        self.assertGreater(liability, 0)

        statement = partner_statement(
            self.company,
            "supplier",
            self.supplier,
            None,
            self.today,
        )

        receipt_lines = [line for line in statement["lines"] if "استلام شحنة" in line["doc_type"]]
        self.assertEqual(len(receipt_lines), 1, "حركة استلام الشحنة ظاهرة في الكشف")
        self.assertEqual(Decimal(receipt_lines[0]["credit"]), liability)
        self.assertEqual(Decimal(statement["closing_balance"]), liability, "الكشف يطابق رصيد 2000")
        self.assertEqual(Decimal(statement["closing_balance"]), self._ledger_2000())

    def test_statement_keeps_chronological_order_with_invoices(self):
        self._received_shipment()
        statement = partner_statement(self.company, "supplier", self.supplier, None, self.today)
        dates = [line["date"] for line in statement["lines"]]
        self.assertEqual(dates, sorted(dates), "الحركات مرتبة زمنيًا مع بعضها")
