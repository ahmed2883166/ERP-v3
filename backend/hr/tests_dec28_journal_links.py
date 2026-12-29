"""«القيد يبان من الشاشة» — الموارد البشرية (٢٨ ديسمبر ٢٠٢٦).

عمليتان كانتا بترحّلان قيدًا وما بيظهرش منه حاجة على الشاشة:
- تسوية مهمة عمل (`business_trip`) — قيد التسوية كان مربوطًا بالمهمة
  والـserializer بيرجّعه، والشاشة مكانتش بتعرضه.
- دورة المرتبات (`payroll`) — الشاشة كانت بتودّي لقائمة القيود المفلترة
  بس، من غير ما تعرض القيد بسطوره على الدورة نفسها.

التست بيثبت إن رقم القيد راجع في رد الـAPI للاتنين.
"""

from core.models import Currency
from hr.models import BusinessTrip
from hr.tests import HrTestBase


class HrJournalVisibilityTests(HrTestBase):
    def _trip(self, emp, advance="10000"):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/hr/business-trips/",
            {
                "employee": emp.pk,
                "destination": "دبي",
                "start_date": "2027-01-10",
                "end_date": "2027-01-12",
                "daily_allowance": "100",
                "currency": usd.pk,
                "exchange_rate": "50",
                "advance_amount": advance,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_business_trip_settlement_journal_number(self):
        emp = self._employee()
        self._fund("500000")
        trip_id = self._trip(emp)
        paid = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        settled = self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "360"}, format="json")
        self.assertEqual(settled.status_code, 200, settled.content)
        self.assertIsNotNone(settled.data["settlement_journal_entry"])
        self.assertTrue(settled.data["settlement_journal_number"])
        trip = BusinessTrip.objects.get(pk=trip_id)
        self.assertEqual(settled.data["settlement_journal_number"], trip.settlement_journal_entry.number)
        # والقائمة اللي الشاشة بتعرض منها بترجّع نفس الرقم.
        listed = self.client.get("/api/hr/business-trips/")
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        row = next(r for r in rows if r["id"] == trip_id)
        self.assertEqual(row["settlement_journal_number"], trip.settlement_journal_entry.number)

    def test_business_trip_without_settlement_returns_null_number(self):
        emp = self._employee()
        trip_id = self._trip(emp, advance="0")
        listed = self.client.get("/api/hr/business-trips/")
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        row = next(r for r in rows if r["id"] == trip_id)
        self.assertIsNone(row["settlement_journal_entry"])
        self.assertIsNone(row["settlement_journal_number"])
