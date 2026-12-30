"""سباق حقيقي على إيصال العميل: طلبان متوازيان بنفس المفتاح.

التستات القائمة تغطي إعادة الإرسال المتتابعة. هنا نثبت أن ضغطة مزدوجة
فعلية (طلبان في اللحظة نفسها، كلٌّ في اتصال قاعدة بيانات مستقل) تُنتج
إيصالًا واحدًا وسلفة واحدة وحركة خزينة واحدة: قفل صف العميل + قيد
الشركة/المفتاح الفريد هما الحارس، لا الفحص المسبق وحده.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance, CustomerReceipt
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction

URL = "/api/retail/customer-receipts/"


class CustomerReceiptIdempotencyRaceTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل سباق", opening_balance=0)
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق سباق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.today = str(datetime.date.today())

    def _payload(self, key="rcpt-race-1"):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.treasury.pk,
            "receipt_date": self.today,
            "amount": "5000",
            "manual_allocations": False,
            "idempotency_key": key,
        }

    def test_two_parallel_requests_with_same_key_create_one_receipt_and_one_advance(self):
        payload = self._payload()
        barrier = threading.Barrier(2)
        responses = []
        errors = []

        def worker():
            client = APIClient()
            client.force_authenticate(user=self.user)
            try:
                barrier.wait(timeout=10)
                responses.append(client.post(URL, payload, format="json"))
            except Exception as exc:
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertFalse(errors, errors)
        self.assertEqual(len(responses), 2)
        self.assertEqual(sorted(response.status_code for response in responses), [200, 201])
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 1)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 1)
