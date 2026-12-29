"""بند ٤٧ من جرد ٢٠ ديسمبر — مسودات الخزينة المحبوسة.

مسودة تحويل أو حركة عملة بلا قيد ولا حركة خزينة. لو أُقفلت السنة التي تحمل
تاريخها بعد إنشائها، رفض حارس الفترة المقفلة ترحيلها، و`http_method_names`
لم تكن تحوي `delete` فترجع 405 — فلا مسار يخرج المسودة من الحجز.
الحل: حذف المسودة وحدها (المرحّلة والمعكوسة لها مسار العكس).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryFxTransaction, TreasuryTransfer


class DraftDeleteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())

    def _transfer(self, *, draft):
        body = {
            "from_account": self.cash.pk,
            "to_account": self.bank.pk,
            "amount": "1500",
            "transfer_date": self.today,
            "description": "تحويل اختبار",
        }
        if draft:
            body["draft"] = True
        resp = self.client.post("/api/treasury/transfers/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_draft_transfer_can_be_deleted(self):
        transfer_id = self._transfer(draft=True)
        resp = self.client.delete(f"/api/treasury/transfers/{transfer_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(TreasuryTransfer.objects.filter(pk=transfer_id).exists())

    def test_posted_transfer_cannot_be_deleted(self):
        transfer_id = self._transfer(draft=False)
        resp = self.client.delete(f"/api/treasury/transfers/{transfer_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        # الحارس المركزي (٢٨/١٢) يسبق فحص الحالة: نصّه يشرح أن القيد حرّك
        # خزينة/بنك. الرفض نفسه هو المحمي، ونصّه تغيّر مع الحارس.
        self.assertIn("لا يمكن حذف تحويل", str(resp.data))
        self.assertIn("خزينة", str(resp.data))
        self.assertTrue(TreasuryTransfer.objects.filter(pk=transfer_id).exists())

    def test_draft_fx_transaction_can_be_deleted(self):
        # حركة عملة أجنبية مسودة: تُنشأ بالمبلغ الأجنبي وسعر الصرف.
        from core.models import Currency

        currency = Currency.objects.create(code="USD", name_ar="دولار", symbol="$")
        # حساب بالعملة الأجنبية من أول إنشائه: عملة حساب الخزينة لا تُغيَّر
        # بعد وجود رصيد عليه.
        usd_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=currency,
        )
        doc = TreasuryFxTransaction.objects.create(
            company=self.company,
            treasury_account=usd_bank,
            kind="RECEIPT",
            currency=currency,
            amount_fc=Decimal("100"),
            exchange_rate=Decimal("50"),
            base_amount=Decimal("5000"),
            transaction_date=datetime.date.today(),
            counterpart_account=get_account(self.company, "6000"),
            status=TreasuryFxTransaction.Status.DRAFT,
        )
        resp = self.client.delete(f"/api/treasury/fx-transactions/{doc.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(TreasuryFxTransaction.objects.filter(pk=doc.pk).exists())
