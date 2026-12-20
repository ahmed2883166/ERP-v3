"""إعادة إرسال إيصال العميل بنفس المفتاح لا تكرر القبض أو السلفة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import CustomerAdvance, CustomerReceipt
from retail.services import record_customer_advance_from_receipt
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction

URL = "/api/retail/customer-receipts/"


class CustomerReceiptIdempotencyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل إيصال", opening_balance=0)
        self.today = datetime.date.today()
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق إيصالات",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, amount="5000", **extra):
        payload = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.treasury.pk,
            "receipt_date": str(self.today),
            "amount": amount,
            "manual_allocations": False,
        }
        payload.update(extra)
        return payload

    def test_same_key_replays_one_receipt_advance_and_treasury_transaction(self):
        payload = self._payload(idempotency_key="receipt-retry-1")
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        first = self.client.post(URL, payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        receipt = CustomerReceipt.objects.get(pk=first.data["id"])
        advance = CustomerAdvance.objects.get(source_receipt=receipt)
        self.assertEqual(advance.idempotency_key, f"receipt:{receipt.pk}")
        treasury_balance = TreasuryAccount.objects.get(pk=self.treasury.pk).current_balance

        # Re-running the helper for the same persisted receipt returns its advance.
        replayed_advance = record_customer_advance_from_receipt(receipt, Decimal("5000"), created_by=self.user)
        self.assertEqual(replayed_advance.pk, advance.pk)

        second = self.client.post(URL, payload, format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 1)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 1)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.treasury.pk).current_balance, treasury_balance)

    def test_same_key_with_different_payload_is_conflict_without_second_posting(self):
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        first = self.client.post(URL, self._payload(idempotency_key="receipt-retry-2"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        balance = TreasuryAccount.objects.get(pk=self.treasury.pk).current_balance

        second = self.client.post(URL, self._payload(amount="6000", idempotency_key="receipt-retry-2"), format="json")
        self.assertEqual(second.status_code, 409, second.content)
        self.assertIn("مفتاح عدم التكرار", str(second.content, "utf-8"))
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 1)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 1)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.treasury.pk).current_balance, balance)

    def test_without_key_keeps_existing_create_behavior(self):
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        first = self.client.post(URL, self._payload(), format="json")
        second = self.client.post(URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.data["id"], second.data["id"])
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 2)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 2)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 2)

    def test_same_key_is_scoped_to_company(self):
        first = self.client.post(URL, self._payload(idempotency_key="shared-key"), format="json")
        self.assertEqual(first.status_code, 201, first.content)

        company2 = create_company_with_setup(name=unique_company_name("شركة إيصالات ثانية"))
        seed_default_chart(company2)
        activate_core_modules(company2)
        activate_activity(company2, "retail")
        roles2 = seed_default_roles(company2)
        branch2 = company2.branches.filter(is_main=True).first()
        user2 = User.objects.create_user(
            username=f"receipt-idempotency-{company2.pk}",
            password="pass1234",
            role=User.Role.ADMIN,
            company=company2,
            branch=branch2,
        )
        assign_role(user2, roles2["admin"], company2, branch2)
        customer2 = create_customer_with_opening(company=company2, name="عميل شركة ثانية", opening_balance=0)
        treasury2 = TreasuryAccount.objects.create(
            company=company2,
            branch=branch2,
            name="صندوق شركة ثانية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company2, "1000"),
        )
        self.client.force_authenticate(user=user2)
        second = self.client.post(
            URL,
            {
                "branch": branch2.pk,
                "customer": customer2.pk,
                "treasury_account": treasury2.pk,
                "receipt_date": str(self.today),
                "amount": "5000",
                "manual_allocations": False,
                "idempotency_key": "shared-key",
            },
            format="json",
        )
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(second.data["id"], first.data["id"])
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 1)
        self.assertEqual(CustomerReceipt.objects.filter(company=company2).count(), 1)
