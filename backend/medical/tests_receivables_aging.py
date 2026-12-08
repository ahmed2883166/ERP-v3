"""Medical patient and insurer balances are included in receivables aging."""

from decimal import Decimal

from django.utils import timezone

from reports.services import ar_aging

from .tests import MedicalBase


class MedicalReceivablesAgingTests(MedicalBase):
    def test_patient_and_insurer_shares_appear_in_separate_aging_groups(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="1000")
        self._post_invoice(invoice["id"])

        report = ar_aging(self.company, timezone.localdate())

        medical = report["medical"]
        self.assertEqual(Decimal(medical["patient_total"]), Decimal("300.00"))
        self.assertEqual(Decimal(medical["insurance_total"]), Decimal("700.00"))
        self.assertEqual(Decimal(medical["total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(medical["patient_buckets"]["current"]), Decimal("300.00"))
        self.assertEqual(Decimal(medical["insurance_buckets"]["current"]), Decimal("700.00"))
        self.assertEqual(medical["patients"][0]["patient_name"], "محمد أحمد")
        self.assertEqual(medical["insurance_companies"][0]["insurance_company"], "شركة التأمين الأهلية")
