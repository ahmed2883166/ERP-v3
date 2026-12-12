"""fixes29 wave6 — services: طريقة الفوترة تُجمَّد بعد أول أمر شغل أو دورة."""

from decimal import Decimal

from .models import ServiceContract, ServiceOrder
from .tests import ServicesBase


class BillingModeFreezeTests(ServicesBase):
    def _contract(self):
        resp = self.client.post(
            "/api/services/contracts/",
            {
                "customer": self.customer.pk,
                "branch": self.branch.pk,
                "title": "عقد صيانة",
                "service_type": "صيانة",
                "start_date": str(self.today),
                "billing_mode": ServiceContract.BillingMode.ONE_OFF,
                "price": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_billing_mode_can_change_while_the_contract_is_untouched(self):
        contract = self._contract()
        resp = self.client.patch(
            f"/api/services/contracts/{contract['id']}/",
            {"billing_mode": ServiceContract.BillingMode.MONTHLY},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_billing_mode_is_frozen_after_a_work_order(self):
        contract = self._contract()
        ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            contract_id=contract["id"],
            title="زيارة",
            scheduled_date=self.today,
            amount=Decimal("500"),
            status=ServiceOrder.Status.DONE,
            checklist=[],
        )
        resp = self.client.patch(
            f"/api/services/contracts/{contract['id']}/",
            {"billing_mode": ServiceContract.BillingMode.MONTHLY},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("billing_mode", resp.json())
        contract_row = ServiceContract.objects.get(pk=contract["id"])
        self.assertEqual(contract_row.billing_mode, ServiceContract.BillingMode.ONE_OFF)
