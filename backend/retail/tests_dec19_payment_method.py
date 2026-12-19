"""M-040 — دفعات مختلطة: طريقة معروفة وحساب من نوعها.

كانت دفعة «نقدي» على حساب بنكي (أو طريقة غير معروفة) تمرّ للمسلسل بلا
فحص، فتصل للخدمة وتُتجاهل صامتة في مطابقة الدرج أو ترفع 500 عند الترحيل،
والمحصّل النقدي للوردية يظهر غلطًا.
"""

import datetime

from accounting.services import get_account
from approvals.tests import ApprovalTests
from treasury.models import TreasuryAccount


class PaymentMethodGuardTests(ApprovalTests):
    def setUp(self):
        super().setUp()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=0,
        )

    def _post_mixed(self, payments):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "MIXED",
            "invoice_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
            "payments": payments,
        }
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_cash_payment_on_a_bank_account_is_refused(self):
        resp = self._post_mixed(
            [
                {"method": "CASH", "treasury_account": self.bank.pk, "amount": "100"},
                {"method": "BANK", "treasury_account": self.bank.pk, "amount": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نقدي", str(resp.content, "utf-8"))

    def test_bank_payment_on_the_cash_box_is_refused(self):
        resp = self._post_mixed(
            [
                {"method": "CASH", "treasury_account": self.cash.pk, "amount": "100"},
                {"method": "BANK", "treasury_account": self.cash.pk, "amount": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_unknown_method_is_refused(self):
        resp = self._post_mixed(
            [
                {"method": "CRYPTO", "treasury_account": self.cash.pk, "amount": "100"},
                {"method": "BANK", "treasury_account": self.bank.pk, "amount": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_correct_mixed_payments_pass(self):
        resp = self._post_mixed(
            [
                {"method": "CASH", "treasury_account": self.cash.pk, "amount": "100"},
                {"method": "BANK", "treasury_account": self.bank.pk, "amount": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_missing_method_defaults_to_cash_and_is_guarded(self):
        """بلا طريقة = نقدي (افتراضي النموذج) — والفحص كان يُعفى عند الغياب."""
        resp = self._post_mixed(
            [
                {"treasury_account": self.bank.pk, "amount": "100"},
                {"method": "BANK", "treasury_account": self.bank.pk, "amount": "100"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نقدي", str(resp.content, "utf-8"))
