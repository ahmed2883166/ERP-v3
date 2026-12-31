"""المتأخرات في أعمار الموردين تشمل شحنات الاستيراد المستحقة (٣١ ديسمبر).

`ap_aging` كان يدخل صفوف الشحنات في شرائح الأعمار وإجمالي رصيد المورد، لكن
حلقة `overdue_total` كانت تمر على فواتير الشراء والافتتاحي والتكاليف
الإضافية فقط. فمورّد ذمته كلها شحنة استيراد قديمة كان يظهر «متأخرات = ٠»
بينما شريحة ٩٠+ تحمل المبلغ — تناقض داخل التقرير نفسه.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import receive_shipment, shipment_supplier_liabilities
from foreigntrade.tests import TradeBase
from reports.services import ap_aging


class ApAgingShipmentOverdueTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()

    def _old_shipment(self):
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="50")
        # شحنة مستلمة قبل ١٢٠ يومًا: ذمتها متأخرة بكل شرائحها.
        old_date = self.today - datetime.timedelta(days=120)
        shipment.arrival_date = old_date
        shipment.shipping_date = old_date - datetime.timedelta(days=20)
        shipment.save(update_fields=["arrival_date", "shipping_date"])
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_overdue_total_includes_an_old_import_shipment(self):
        self._old_shipment()
        remaining = sum(
            (Decimal(str(row["remaining"])) for row in shipment_supplier_liabilities(self.company)),
            Decimal("0"),
        )
        self.assertGreater(remaining, 0, "الشحنة المستلمة تفتح ذمة مورد")

        report = ap_aging(self.company, self.today)

        self.assertEqual(Decimal(report["overdue"]), remaining, "المتأخرات تشمل الشحنة المستحقة القديمة")
        row = next(item for item in report["suppliers"] if item["supplier_id"] == self.supplier.pk)
        self.assertEqual(Decimal(row["overdue"]), remaining, "المتأخر لكل مورد يشمل الشحنة")
        self.assertGreater(Decimal(report["buckets"]["over_90"]), 0, "الشحنة في شريحة ٩٠+")

    def test_overdue_adds_shipment_and_invoice_for_the_same_supplier(self):
        self._old_shipment()
        shipment_part = sum(
            (Decimal(str(row["remaining"])) for row in shipment_supplier_liabilities(self.company)),
            Decimal("0"),
        )

        report = ap_aging(self.company, self.today)
        row = next(item for item in report["suppliers"] if item["supplier_id"] == self.supplier.pk)

        self.assertGreaterEqual(Decimal(row["overdue"]), shipment_part)
        self.assertEqual(Decimal(row["overdue"]), Decimal(row["over_90"]), "المتأخر = ما هو أقدم من تاريخ القطع")
