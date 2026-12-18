"""بند ٤١ — تحصيل مستخلص بتاريخ يسبق تاريخ المستخلص.

التحصيل مرتبط بمستخلص: تاريخه لا يسبق تاريخ المستخلص، وإلا ظهرت نقدية
تحصيل في فترة قبل أن يوجد المستند الذي أنشأ الحق.
"""

import datetime
from decimal import Decimal

from contracting.tests import ContractingBillingTests


class CollectionBeforeBillingDateTests(ContractingBillingTests):
    def test_collection_before_billing_date_refused(self):
        billing = self._approve(self._make_billing()["id"])
        before = datetime.date.fromisoformat(self.today) - datetime.timedelta(days=10)
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": str(before),
                "amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
