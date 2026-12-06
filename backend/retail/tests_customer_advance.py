"""دفعات مقدمة من العملاء: التزام إيراد مقدم 2140 ثم اعتراف بالإيراد."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance
from retail.services import (
    create_customer_advance,
    recognize_customer_advance,
    reverse_customer_advance,
    reverse_customer_advance_recognition,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من سطور القيود الفعالة (الأصل+العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class CustomerAdvanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل مقدم", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.today = datetime.date.today()

    def _advance(self, amount="5000"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=self.today,
            created_by=self.user,
        )

    def test_advance_posts_liability_not_revenue_or_receivable(self):
        advance = self._advance()
        self.assertEqual(advance.number, "ADV-00001")
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        # نقدية +5000، التزام إيراد مقدم دائن 5000، لا ذمم ولا إيراد.
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("5000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-5000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("15000"))

    def test_partial_then_full_recognition(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_RECOGNIZED)
        self.assertEqual(advance.remaining_amount, Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-3000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-2000"))

        recognize_customer_advance(advance, amount=Decimal("3000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.RECOGNIZED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-5000"))

    def test_over_recognition_refused(self):
        advance = self._advance("1000")
        with self.assertRaises(ValueError):
            recognize_customer_advance(advance, amount=Decimal("1001"), created_by=self.user)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))

    def test_reverse_recognition_restores_liability(self):
        advance = self._advance()
        recognition = recognize_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        reverse_customer_advance_recognition(recognition, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(advance.recognized_amount, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-5000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        with self.assertRaises(ValueError):
            reverse_customer_advance_recognition(recognition, created_by=self.user)

    def test_reverse_advance_restores_cash_and_liability(self):
        advance = self._advance()
        reverse_customer_advance(advance, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))
        with self.assertRaises(ValueError):
            reverse_customer_advance(advance, created_by=self.user)
        with self.assertRaises(ValueError):
            recognize_customer_advance(advance, amount=Decimal("100"), created_by=self.user)

    def test_reverse_advance_blocked_with_open_recognition(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("1000"), created_by=self.user)
        with self.assertRaises(ValueError):
            reverse_customer_advance(advance, created_by=self.user)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-4000"))

    def test_api_create_recognize_reverse(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/customer-advances/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "amount": "3000",
                "advance_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        advance_id = resp.data["id"]
        self.assertEqual(resp.data["remaining_amount"], "3000.00")

        resp = client.post(
            f"/api/retail/customer-advances/{advance_id}/recognize/",
            {"amount": "1200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "PARTIALLY_RECOGNIZED")
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1800"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-1200"))

        resp = client.post(f"/api/retail/customer-advances/{advance_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
