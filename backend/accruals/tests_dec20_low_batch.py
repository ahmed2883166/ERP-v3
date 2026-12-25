"""بنود منخفضة ٢٠ ديسمبر — مستحقات ومقدمات.

AST-15: مفتاح عدم تكرار المقدم كان يعيد السجل القديم ولو اختلفت البيانات.
AST-13: عكس قسط إطفاء بعد إقفال سنته كان يعيد الشهر مستحقًا فيحبس إقفال
السنة التالية (لا يمكن ترحيل قسط في فترة مقفلة).
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from accruals.models import Prepayment
from accruals.services import (
    amortize_prepayment,
    due_prepayment_amortization,
    reverse_amortization,
)

from .tests import AccrualsTestBase


class IdempotentPrepaymentTests(AccrualsTestBase):
    def _post(self, **overrides):
        payload = {
            "expense_account": self.exp6000.pk,
            "total_amount": "1200",
            "months": 12,
            "start_month": "2026-01-01",
            "description": "إيجار",
            "treasury_account": self.cash.pk,
            "record_date": "2026-01-01",
            "idempotency_key": "prep-key-1",
        }
        payload.update(overrides)
        return self.client.post("/api/accruals/prepayments/", payload, format="json")

    def test_same_key_same_payload_returns_existing(self):
        first = self._post()
        self.assertEqual(first.status_code, 201, first.content)
        again = self._post()
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.data["id"], first.data["id"])
        self.assertEqual(Prepayment.objects.filter(idempotency_key="prep-key-1").count(), 1)

    def test_same_key_different_amount_is_rejected(self):
        first = self._post()
        self.assertEqual(first.status_code, 201, first.content)
        second = self._post(total_amount="2400")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("مفتاح عدم التكرار", str(second.data))
        # الطلب المختلف لم يُسجَّل، والسجل الأصلي كما هو.
        self.assertEqual(Prepayment.objects.filter(idempotency_key="prep-key-1").count(), 1)
        self.assertEqual(Prepayment.objects.get(idempotency_key="prep-key-1").total_amount, Decimal("1200"))

    def test_same_key_different_start_month_is_rejected(self):
        self.assertEqual(self._post().status_code, 201)
        second = self._post(start_month="2026-02-01")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("شهر البداية", str(second.data))


class ReversedAmortizationCloseTests(AccrualsTestBase):
    def _prepayment(self):
        prep = Prepayment.objects.create(
            company=self.company,
            description="تأمين 2025",
            branch=self.company.branches.filter(is_main=True).first(),
            expense_account=self.exp6000,
            treasury_account=self.cash,
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(2025, 1, 1),
            record_date=datetime.date(2025, 1, 1),
            created_by=self.user,
        )
        return prep

    def test_reversal_after_month_end_is_not_due_again(self):
        """قسط ديسمبر 2025 عُكس في يناير 2026 لا يُطالب به إقفال 2026."""
        prep = self._prepayment()
        december = amortize_prepayment(prep, 2025, 12, created_by=self.user)
        reverse_amortization(december.pk, actor=self.user, reversal_date=datetime.date(2026, 1, 5))
        december.refresh_from_db()
        self.assertEqual(december.status, "REVERSED")
        reversal = JournalEntry.objects.get(reversal_of=december.journal_entry)
        self.assertEqual(reversal.entry_date, datetime.date(2026, 1, 5))
        due = due_prepayment_amortization(self.company, datetime.date(2026, 12, 31))
        months = [row for row in due if row["prepayment_id"] == prep.pk]
        # يناير-نوفمبر 2025 مستحقة (لم تُرحَّل)، وديسمبر لا: عُكس بعد نهاية شهره.
        self.assertEqual(months[0]["months"], 11)
        self.assertEqual(months[0]["amount"], Decimal("1100"))
