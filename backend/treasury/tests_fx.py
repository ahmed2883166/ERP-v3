"""FX-01: حركة خزينة بعملة أجنبية — معاينة، ترحيل صريح، عكس، وفروق غير محققة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryFxTransaction
from .services import (
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
    preview_treasury_fx,
    reverse_treasury_fx,
    unrealized_fx_summary,
)


class TreasuryFxTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        # 6000 لا 1100: الحساب الرقابي لدفتر العملاء مرفوض كطرف حركة خزينة يدوية.
        self.counterpart = get_account(self.company, "6000")
        self.today = datetime.date.today()

    def _draft(self, fc="100", rate="50"):
        return create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=fc,
            exchange_rate=rate,
            transaction_date=self.today,
            description="تحصيل دولاري",
            counterpart_account=self.counterpart,
            created_by=self.user,
        )

    def test_preview_computes_base_without_writing(self):
        result = preview_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc="100",
            exchange_rate="50.5",
        )
        self.assertEqual(result["base_amount"], "5050.00")
        self.assertEqual(result["balance_after"], "5050.00")
        self.assertEqual(TreasuryFxTransaction.objects.count(), 0)

    def test_preview_rejects_zero_rate(self):
        with self.assertRaises(ValueError):
            preview_treasury_fx(
                company=self.company,
                treasury_account=self.account,
                kind="RECEIPT",
                currency=self.usd,
                amount_fc="100",
                exchange_rate="0",
            )

    def test_draft_posts_nothing_until_explicit_post(self):
        doc = self._draft()
        self.assertEqual(doc.status, TreasuryFxTransaction.Status.DRAFT)
        self.assertIsNone(doc.treasury_transaction)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("0"))
        self.assertEqual(doc.base_amount, Decimal("5000.00"))

    def test_post_creates_treasury_transaction_and_journal(self):
        doc = post_treasury_fx(self._draft(), created_by=self.user)
        doc.refresh_from_db()
        self.account.refresh_from_db()
        self.assertEqual(doc.status, TreasuryFxTransaction.Status.POSTED)
        self.assertIsNotNone(doc.treasury_transaction)
        self.assertEqual(doc.treasury_transaction.amount, Decimal("5000.00"))
        self.assertEqual(self.account.current_balance, Decimal("5000.00"))
        lines = {
            line.account.code: (line.debit, line.credit) for line in doc.treasury_transaction.journal_entry.lines.all()
        }
        self.assertEqual(lines["1010"], (Decimal("5000.00"), Decimal("0")))
        # المسودة المرحّلة لا تُرحَّل مرتين.
        with self.assertRaises(ValueError):
            post_treasury_fx(doc, created_by=self.user)

    def test_reverse_posts_opposite_and_marks_reversed(self):
        doc = post_treasury_fx(self._draft(), created_by=self.user)
        doc = reverse_treasury_fx(doc, created_by=self.user)
        doc.refresh_from_db()
        self.account.refresh_from_db()
        self.assertEqual(doc.status, TreasuryFxTransaction.Status.REVERSED)
        self.assertEqual(self.account.current_balance, Decimal("0"))
        with self.assertRaises(ValueError):
            reverse_treasury_fx(doc, created_by=self.user)

    def test_unrealized_summary_and_posting(self):
        post_treasury_fx(self._draft(fc="100", rate="50"), created_by=self.user)
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=self.today,
            rate=Decimal("55"),
        )
        summary = unrealized_fx_summary(self.company, self.today)
        self.assertEqual(summary["total_difference"], "500.00")
        self.assertEqual(summary["rows"][0]["book_value"], "5000.00")
        result = post_unrealized_fx(self.company, self.today, user=self.user)
        self.assertIn("journal_entry_id", result)
        # ربح غير محقق في 4720 لا في 4710 المحقق.
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.get(pk=result["journal_entry_id"])
        codes = {line.account.code for line in entry.lines.all()}
        self.assertIn("4720", codes)
        self.assertNotIn("4710", codes)

    def test_api_preview_and_post_flow(self):
        client = APIClient()
        client.force_authenticate(self.user)
        headers = {"HTTP_X_COMPANY": str(self.company.pk)}
        preview = client.post(
            "/api/treasury/fx-transactions/preview/",
            {
                "treasury_account": self.account.pk,
                "kind": "RECEIPT",
                "currency": self.usd.pk,
                "amount_fc": "10",
                "exchange_rate": "50",
            },
            format="json",
            **headers,
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(preview.json()["base_amount"], "500.00")
        created = client.post(
            "/api/treasury/fx-transactions/",
            {
                "treasury_account": self.account.pk,
                "kind": "RECEIPT",
                "currency": self.usd.pk,
                "amount_fc": "10",
                "exchange_rate": "50",
                "transaction_date": str(self.today),
                "counterpart_account": self.counterpart.pk,
                "description": "تحصيل",
            },
            format="json",
            **headers,
        )
        self.assertEqual(created.status_code, 201, created.content)
        doc_id = created.json()["id"]
        posted = client.post(f"/api/treasury/fx-transactions/{doc_id}/post/", {}, format="json", **headers)
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.json()["status"], "POSTED")
