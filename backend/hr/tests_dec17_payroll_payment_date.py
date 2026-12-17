"""تاريخ صرف المرتبات: الصرف يُؤرخ بيوم الدفع الفعلي لا بتاريخ الدورة المجدول.

القيد عند الصرف هو ٢٢٠٠ ← الخزينة، أي حركة نقد؛ والنقد يتحرك يوم ما يتحرك.
فدورة مجدولة في المستقبل تُصرف النهاردة بنجاح وقيدها بتاريخ اليوم، وتاريخ
صرف مستقبلي يُرفض (حارس core.posting_dates).
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction


class PayrollPaymentDateTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        # تمويل الخزينة النهاردة: الصرف يُؤرخ باليوم، فلا بد أن يكفي الرصيد اليوم.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=self.today,
            description="تمويل الصندوق قبل صرف المرتبات",
        )

    def _posted_cycle(self):
        self._employee()
        cycle_id = self._cycle(payment=str(self.today + datetime.timedelta(days=40)))
        self._run_cycle_to(cycle_id, "posted")
        return cycle_id

    def test_future_scheduled_cycle_is_paid_today_with_todays_entry(self):
        cycle_id = self._posted_cycle()
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        transaction = (
            TreasuryTransaction.objects.filter(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT)
            .order_by("-id")
            .first()
        )
        self.assertEqual(transaction.transaction_date, self.today)
        self.assertEqual(transaction.journal_entry.entry_date, self.today)

    def test_future_payment_date_is_refused(self):
        cycle_id = self._posted_cycle()
        future = self.today + datetime.timedelta(days=5)
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk, "payment_date": str(future)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("في المستقبل", str(resp.content, "utf-8"))
