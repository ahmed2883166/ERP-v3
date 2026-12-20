"""MD-02: قيد صرف الروشتة بتاريخ الصرف الفعلي لا تاريخ الزيارة.

صرف متأخر لزيارة قديمة كان يُرحّل تكلفة الدواء بتاريخ الزيارة ويُخرج
المخزون اليوم — فترى تقارير الفترة مصروفًا في شهر وتقارير المخزون
حركة في شهر آخر. القيد الآن بتاريخ خروج المخزون نفسه، وإن كانت فترته
مقفلة يُرفض الصرف كله بلا أثر على المخزون.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from accounting.models import JournalEntry
from core.models import Period
from core.services import create_fiscal_year
from retail.models import Stock, StockMovement

from .models import Prescription
from .tests import MedicalBase, journal_lines


def close_period_containing(company, day):
    create_fiscal_year(company, day.year)
    Period.objects.filter(
        fiscal_year__company=company,
        start_date__lte=day,
        end_date__gte=day,
    ).update(is_closed=True)


def open_year(company, day):
    create_fiscal_year(company, day.year)


class DispenseDateTests(MedicalBase):
    def _make_visit_on(self, visit_date):
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": str(visit_date),
                "diagnosis": "نزلة برد حادة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_late_dispense_posts_cost_on_dispense_date_not_visit_date(self):
        today = timezone.localdate()
        old_visit_date = today - datetime.timedelta(days=60)
        open_year(self.company, today)
        if old_visit_date.year != today.year:
            open_year(self.company, old_visit_date)
        visit = self._make_visit_on(old_visit_date)
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        # فترة الزيارة القديمة تُقفل بعد تسجيل الزيارة وقبل الصرف: تسجيل
        # زيارة في فترة مقفلة مرفوض بذاته، والمقصود هنا ألا يعود الصرف
        # المتأخر إلى فترة الزيارة.
        close_period_containing(self.company, old_visit_date)
        self._dispense(rx["id"])

        entry = JournalEntry.objects.get(
            source_type="prescription_dispense",
            description__contains=visit["number"],
        )
        self.assertEqual(entry.entry_date, today)
        self.assertEqual(journal_lines(entry)["5000"], (Decimal("100"), Decimal("0")))
        # حركة المخزون والقيد على تاريخ واحد — لا انفصال بين تقرير الفترة
        # وتقرير المخزون.
        movement = StockMovement.objects.get(source_type="prescription_line")
        self.assertEqual(timezone.localtime(movement.created_at).date(), entry.entry_date)

    def test_closed_period_for_dispense_date_refuses_and_consumes_nothing(self):
        today = timezone.localdate()

        # الزيارة والروشتة تُسجَّلان في فترة مفتوحة: تسجيل زيارة في فترة
        # مقفلة مرفوض بذاته (وهو حدّ مختلف يُختبر في مكانه). المقصود هنا
        # الصرف المتأخر، فيُقفل اليوم بعد التسجيل وقبل الصرف.
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        close_period_containing(self.company, today)
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فترة مقفلة", str(resp.data))

        # لا نصف صرف: المخزون والحركات والروشتة والقيد كما كانت.
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("10"))
        self.assertFalse(StockMovement.objects.filter(source_type="prescription_line").exists())
        self.assertFalse(JournalEntry.objects.filter(source_type="prescription_dispense").exists())
        self.assertEqual(Prescription.objects.get(pk=rx["id"]).status, Prescription.Status.DRAFT)
        self.assertFalse(Prescription.objects.get(pk=rx["id"]).lines.filter(dispensed=True).exists())
