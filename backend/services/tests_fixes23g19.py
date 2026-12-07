"""fixes23 G19: عقد مكتمل لا يولّد اشتراكًا بعد انتهائه، ولا أمر شغل عليه."""

import datetime

from services.models import ServiceBillingCycle, ServiceContract
from services.services import generate_due_invoices

from .tests import ServicesBase


class CompletedContractTests(ServicesBase):
    def _monthly(self, **overrides):
        payload = {
            "title": "اشتراك شهري",
            "billing_mode": "MONTHLY",
            "price": "3000",
            "start_date": "2026-01-01",
            "billing_day": 1,
        }
        payload.update(overrides)
        contract = self.make_contract(**payload)
        self.activate_contract(contract["id"])
        return contract

    def test_complete_monthly_without_end_date_refused(self):
        contract = self._monthly()
        resp = self.client.post(f"/api/services/contracts/{contract['id']}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(ServiceContract.objects.get(pk=contract["id"]).status, "ACTIVE")

    def test_completed_march_generates_nothing_in_april_may(self):
        contract = self._monthly(end_date="2026-03-31")
        resp = self.client.post(f"/api/services/contracts/{contract['id']}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        result = generate_due_invoices(company=self.company, as_of=datetime.date(2026, 5, 31))
        periods = [c["period_start"] for c in result["created"]]
        self.assertEqual(periods, ["2026-01-01", "2026-02-01", "2026-03-01"])
        self.assertFalse(
            ServiceBillingCycle.objects.filter(contract_id=contract["id"], period_start__gte="2026-04-01").exists()
        )
        # توليد يدوي لفترة بعد الانتهاء مرفوض أيضًا
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": "2026-04-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_legacy_completed_without_end_date_generates_nothing(self):
        contract = self._monthly()
        ServiceContract.objects.filter(pk=contract["id"]).update(status="COMPLETED", end_date=None)
        result = generate_due_invoices(company=self.company, as_of=datetime.date(2026, 5, 31))
        self.assertEqual(result["created"], [])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": "2026-04-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_work_order_on_completed_or_cancelled_contract_refused(self):
        completed = self._monthly(end_date="2026-03-31")
        self.client.post(f"/api/services/contracts/{completed['id']}/complete/", {}, format="json")
        resp = self.client.post(
            "/api/services/orders/",
            {"contract": completed["id"], "title": "زيارة", "scheduled_date": "2026-04-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        cancelled = self.make_contract(title="عقد ملغي")
        self.activate_contract(cancelled["id"])
        resp = self.client.post(f"/api/services/contracts/{cancelled['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/services/orders/",
            {"contract": cancelled["id"], "title": "زيارة", "scheduled_date": "2026-04-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
