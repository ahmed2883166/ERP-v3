"""بند ٣/٧ من مراجعة ١٦ ديسمبر — تحصيل مستخلص بتاريخ مستقبلي."""

import datetime
from decimal import Decimal

from contracting.tests import ContractingBillingTests


class FutureCollectionDateTests(ContractingBillingTests):
    def test_future_collection_date_refused(self):
        billing = self._approve(self._make_billing()["id"])
        future = str(datetime.date.today() + datetime.timedelta(days=30))
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": future,
                "amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
