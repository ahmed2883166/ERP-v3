"""مراجعة 14/12/2026 — استرداد نقدي على إيصال تحصيل معكوس.

الثغرة: post_customer_refund كان يفحص أن الاسترداد لا يتجاوز مبلغ
الإيصال، ولا يفحص أن الإيصال نفسه ما زال قائمًا. إيصال معكوس (رجعت
نقوده للعميل) كان يُسترد عليه نقدًا من جديد — خروج نقد بلا رصيد يقابله.
"""

import datetime
from decimal import Decimal

from retail.services import create_customer_receipt, reverse_customer_receipt

from .models import CustomerRefund
from .services import post_customer_refund
from .tests import ProcurementBaseTests


class RefundOnReversedReceiptTests(ProcurementBaseTests):
    def test_refund_on_reversed_receipt_is_refused(self):
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )
        reverse_customer_receipt(receipt, created_by=self.user)
        refund = CustomerRefund.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            receipt=receipt,
            treasury_account=self.cash,
            number="CREF-9",
            refund_date=datetime.date.today(),
            amount=Decimal("700"),
        )
        with self.assertRaises(ValueError):
            post_customer_refund(refund, user=self.user)
        refund.refresh_from_db()
        self.assertEqual(refund.status, CustomerRefund.Status.DRAFT)
