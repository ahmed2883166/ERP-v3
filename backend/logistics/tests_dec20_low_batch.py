"""T-05/T-06 (منخفض) — ٢٠ ديسمبر.

T-05: مسودة صرف التأمين عبر API كانت مسارًا ميتًا (الحقل غير معلن).
T-06: أرصدة صاحب العربية في تقرير النقل كانت أرصدة اليوم لا تاريخ التقرير،
والدفعة المسودة كانت تُحسب مستحقة بلا قيد.
"""

import datetime
from decimal import Decimal

from partners.models import Supplier

from .models import InsuranceRelease, OwnerAdvance, OwnerSettlement
from .services import logistics_reports
from .tests import LogisticsBase


class InsuranceReleaseDraftTests(LogisticsBase):
    def test_as_draft_creates_draft_release(self):
        owner = Supplier.objects.get(pk=self.owner.pk)
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            settlement_date=datetime.date.today(),
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )
        resp = self.client.post(
            "/api/logistics/insurance-releases/",
            {
                "owner": self.owner.pk,
                "treasury_account": self.treasury.pk,
                "amount": "500",
                "release_date": str(datetime.date.today()),
                "as_draft": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        release = InsuranceRelease.objects.get(pk=resp.data["id"])
        self.assertEqual(release.status, InsuranceRelease.Status.DRAFT)


class OwnerBalanceAsOfTests(LogisticsBase):
    def _row(self, **kwargs):
        report = logistics_reports(self.company, **kwargs)
        rows = [r for r in report["owner_balances"] if r["owner_id"] == self.owner.pk]
        self.assertTrue(rows)
        return rows[0]

    def test_insurance_balance_uses_report_date(self):
        owner = Supplier.objects.get(pk=self.owner.pk)
        today = datetime.date.today()
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            settlement_date=today,
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )
        old = self._row(date_to=today - datetime.timedelta(days=30))
        new = self._row(date_to=today)
        self.assertEqual(Decimal(old["insurance_balance"]), Decimal("0"))
        self.assertEqual(Decimal(new["insurance_balance"]), Decimal("1000"))

    def test_draft_advance_is_not_counted_as_outstanding(self):
        owner = Supplier.objects.get(pk=self.owner.pk)
        OwnerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal("700"),
            advance_date=datetime.date.today(),
            treasury_account=self.treasury,
            status=OwnerAdvance.Status.DRAFT,
        )
        row = self._row()
        self.assertEqual(Decimal(row["advances_remaining"]), Decimal("0"))
