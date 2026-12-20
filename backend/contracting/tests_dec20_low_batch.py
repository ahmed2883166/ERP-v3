"""L-009 (منخفض): مستخلص مدفوع وعليه محجوز.

الحالة تبقى PAID (محصّل الصافي)، والصف يعرض ثلاثة أرقام صريحة:
المحصّل (collected) والمحجوز المتبقي (retention_remaining) وصافي
المستخلص بعد المحجوز (net_after_retention).
"""

from decimal import Decimal

from .tests import ContractingBillingTests


class PaidWithRetentionRowTests(ContractingBillingTests):
    def test_paid_billing_shows_collected_retained_and_net(self):
        billing = self._approve(self._make_billing()["id"])
        resp = self.client.post(
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "36000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/contracting/billings/{billing['id']}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        row = detail.data
        self.assertEqual(row["status"], "PAID")
        self.assertEqual(Decimal(row["collected"]), Decimal("36000.00"))
        self.assertEqual(Decimal(row["retention_remaining"]), Decimal("4000.00"))
        # صافي المستخلص (القابل للتحصيل نقدًا) = 40,000 − 4,000 محجوز
        self.assertEqual(Decimal(row["net_amount"]), Decimal("36000.00"))
