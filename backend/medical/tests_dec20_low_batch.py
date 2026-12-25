"""MED-M8/M9 (منخفض) — ٢٠ ديسمبر.

M8: فاتورة بتاريخ قبل الزيارة كانت تُقبل (إيراد يسبق الخدمة).
M9: زيارة بتاريخ سنة/فترة مقفلة كانت تُقبل ثم يستحيل فوترتها أو صرف روشتتها.
"""

import datetime

from core.models import Period
from core.services import create_fiscal_year

from .tests import MedicalBase


def close_day(company, day):
    create_fiscal_year(company, day.year)
    Period.objects.filter(fiscal_year__company=company, start_date__lte=day, end_date__gte=day).update(is_closed=True)


class VisitDateGuardTests(MedicalBase):
    def _visit_payload(self, visit_date):
        return {
            "branch": self.branch.pk,
            "patient": self.patient["id"],
            "doctor": self.doctor.pk,
            "visit_date": str(visit_date),
            "diagnosis": "نزلة برد",
        }

    def test_visit_in_closed_period_is_refused(self):
        day = datetime.date.today() - datetime.timedelta(days=40)
        create_fiscal_year(self.company, day.year)
        close_day(self.company, day)
        resp = self.client.post("/api/medical/visits/", self._visit_payload(day), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مقفلة", str(resp.data))

    def test_visit_in_open_period_is_accepted(self):
        day = datetime.date.today()
        create_fiscal_year(self.company, day.year)
        resp = self.client.post("/api/medical/visits/", self._visit_payload(day), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class InvoiceBeforeVisitTests(MedicalBase):
    def test_invoice_date_before_visit_is_refused(self):
        day = datetime.date.today()
        create_fiscal_year(self.company, day.year)
        visit = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": str(day),
                "diagnosis": "نزلة برد",
            },
            format="json",
        )
        self.assertEqual(visit.status_code, 201, visit.content)
        resp = self.client.post(
            f"/api/medical/visits/{visit.data['id']}/create_invoice/",
            {
                "invoice_date": str(day - datetime.timedelta(days=3)),
                "examination_fee": "150",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قبل تاريخ الزيارة", str(resp.data))
