"""بند ٤٤ — صرف الروشتة يرحّل بتاريخ اليوم لا تاريخ الزيارة.

العيب: زيارة بتاريخ سابق تُدخل روشتتها لاحقًا كانت تستهلك المخزون وتُرحّل
تكلفتها بتاريخ الإدخال، فيقع استهلاك شهر في شهر آخر (وتُرفض لأن فترة
اليوم مقفلة رغم أن فترة الزيارة مفتوحة).

الإصلاح: تاريخ حركة المخزون وقيد التكلفة = تاريخ الزيارة، والحارس نفسه:
إن كانت فترة الزيارة مقفلة يُرفض الصرف كله بلا أثر.
"""

import datetime

from accounting.models import JournalEntry
from medical.models import Visit
from medical.tests import MedicalBase
from retail.models import StockMovement


class DispenseOnVisitDateTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.product = self._make_product(sku="MED-VISIT-DATE")
        self.visit_day = datetime.date.today() - datetime.timedelta(days=20)

    def _visit_in_the_past(self):
        visit = self._make_visit()
        Visit.objects.filter(pk=visit["id"]).update(visit_date=self.visit_day)
        return visit

    def test_stock_and_cost_are_posted_on_the_visit_date(self):
        visit = self._visit_in_the_past()
        rx = self._make_prescription(visit["id"], self.product, qty="2")

        self._dispense(rx["id"])

        movement = (
            StockMovement.objects.filter(company=self.company, product=self.product, kind=StockMovement.Kind.SALE)
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(movement, "الصرف يجب أن يخرج حركة مخزون")
        self.assertEqual(movement.movement_date, self.visit_day)

        entry = (
            JournalEntry.objects.filter(company=self.company, source_type="prescription_dispense")
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(entry, "الصرف يجب أن يُرحّل قيد تكلفة")
        self.assertEqual(entry.entry_date, self.visit_day)

    def test_today_is_not_used_when_the_visit_is_older(self):
        visit = self._visit_in_the_past()
        rx = self._make_prescription(visit["id"], self.product, qty="1")
        self._dispense(rx["id"])
        entry = (
            JournalEntry.objects.filter(company=self.company, source_type="prescription_dispense")
            .order_by("-id")
            .first()
        )
        self.assertNotEqual(entry.entry_date, datetime.date.today())
