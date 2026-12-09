"""MD-03: صرف الدواء بحركة مخزون من نوع SALE لا يُحتسب مبيعات.

تقرير المبيعات يقرأ بنود فواتير البيع المرحّلة (والمردودات)، لا حركات
المخزون، فلا يظهر دواء صُرف بلا فاتورة مبيعات كبيع لم يُفوتر. الاختبار
يثبّت هذه القاعدة: حركة الصرف تظهر في دفتر حركة المخزون وحده.
"""

from decimal import Decimal

from django.utils import timezone

from reports.services import sales_by_period, sales_by_product
from retail.services import stock_movement_ledger

from .tests import MedicalBase


class DispenseIsNotSalesTests(MedicalBase):
    def test_dispensed_medicine_never_reaches_the_sales_reports(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])

        today = timezone.localdate()
        by_product = sales_by_product(self.company, today, today)
        self.assertEqual(by_product["rows"], [])
        self.assertEqual(Decimal(by_product["total_revenue"]), Decimal("0"))
        by_period = sales_by_period(self.company, today, today)
        self.assertEqual(Decimal(by_period["total"]), Decimal("0"))
        self.assertEqual(by_period["rows"], [])

        # الحركة نفسها موجودة في دفتر حركة المخزون كخروج بنوعها، فالتقارير
        # لا تفقدها — لكنها ليست بيعًا.
        ledger = stock_movement_ledger(
            company=self.company,
            product=product,
            date_from=today,
            date_to=today,
            kind="SALE",
        )
        self.assertEqual(ledger["count"], 1)
        self.assertEqual(Decimal(ledger["rows"][0]["quantity_out"]), Decimal("2"))
        self.assertEqual(ledger["rows"][0]["source_type"], "prescription_line")
