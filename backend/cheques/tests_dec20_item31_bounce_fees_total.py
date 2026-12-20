"""بند ٣١: رسوم الارتداد في الشيك — مجموعها من حركات الخزينة لا عمود في الموديل.

الربط: حركة الخزينة تحمل قيدًا مصدره `cheque_bounce_fee` ورقم الشيك،
فمجموع الرسوم = مجموع حركات الشيك المرحّلة. السيريالايزر يعرضها
`bounce_fees_total` في القائمة وفي «المستحق» معًا، ومحسوبة لصفحة كاملة
في استعلام واحد (لا استعلام لكل صف).
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, bounce_fees_total, charge_bounce_fee, with_bounce_fees
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction

from .tests_dec19_bounce_replacement_and_fee import ChequeReplaceBase


class BounceFeesTotalTests(ChequeReplaceBase):
    def _fund_bank(self, amount="5000"):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=self.today - datetime.timedelta(days=30),
            description="إيداع",
            created_by=self.user,
        )

    def _bounced_with_fee(self, number, fee):
        cheque = self._cheque(number, due_in_days=-10, amount="2000")
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        charge_bounce_fee(
            cheque,
            amount=fee,
            expense_account=get_account(self.company, "6000"),
            user=self.user,
        )
        cheque.refresh_from_db()
        return cheque

    def test_total_reads_the_tagged_treasury_movements(self):
        self._fund_bank()
        cheque = self._bounced_with_fee("CH-FEE-1", "150")
        self.assertEqual(bounce_fees_total(cheque), Decimal("150.00"))

    def test_total_is_zero_without_fees(self):
        cheque = self._cheque("CH-FEE-2", due_in_days=10)
        self.assertEqual(bounce_fees_total(cheque), Decimal("0"))

    def test_total_does_not_leak_between_cheques(self):
        self._fund_bank()
        with_fee = self._bounced_with_fee("CH-FEE-3", "150")
        without_fee = self._bounced_with_fee("CH-FEE-4", "75")
        # إعادة حساب الثانية لا تتأثر بالأولى: الربط برقم الشيك لا بالمصدر وحده.
        self.assertEqual(bounce_fees_total(with_fee), Decimal("150.00"))
        self.assertEqual(bounce_fees_total(without_fee), Decimal("75.00"))

    def test_annotated_queryset_matches_per_cheque_value(self):
        self._fund_bank()
        with_fee = self._bounced_with_fee("CH-FEE-5", "150")
        plain = self._cheque("CH-FEE-6", due_in_days=10)
        totals = {
            row.pk: row.bounce_fees_total for row in with_bounce_fees(Cheque.objects.filter(company=self.company))
        }
        self.assertEqual(totals[with_fee.pk], Decimal("150.00"))
        self.assertEqual(totals[plain.pk], Decimal("0"))

    def test_draft_journal_is_not_a_bounce_fee(self):
        """قيد مسودة ليس رسومًا واقعة: الفلتر على POSTED وحده.

        الحارس المطلوب ضد الريجرشن: لو أُزيل شرط الحالة، حركة مسودة
        تُحسب رسومًا على الشيك.
        """
        self._fund_bank()
        cheque = self._bounced_with_fee("CH-FEE-9", "150")
        movement = TreasuryTransaction.objects.filter(
            journal_entry__source_type="cheque_bounce_fee",
            journal_entry__source_id=str(cheque.pk),
        ).first()
        self.assertIsNotNone(movement)
        journal = movement.journal_entry
        journal.status = "DRAFT"
        journal.save(update_fields=["status"])
        self.assertEqual(bounce_fees_total(cheque), Decimal("0"))
        rows = {
            row.pk: row.bounce_fees_total
            for row in with_bounce_fees(Cheque.objects.filter(company=self.company))
        }
        self.assertEqual(rows[cheque.pk], Decimal("0"))

    def test_list_endpoint_exposes_the_total(self):
        self._fund_bank()
        cheque = self._bounced_with_fee("CH-FEE-7", "150")
        response = self.client.get(f"/api/cheques/cheques/?company={self.company.id}")
        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data
        if isinstance(rows, dict):  # صفحة {count, results}
            rows = rows.get("results", [])
        row = next(r for r in rows if r["id"] == cheque.pk)
        self.assertEqual(Decimal(str(row["bounce_fees_total"])), Decimal("150.00"))

    def test_due_endpoint_exposes_the_total(self):
        self._fund_bank()
        cheque = self._bounced_with_fee("CH-FEE-8", "150")
        # المرتد ليس في «المستحق»؛ نتحقق من شكل الرد أنه يحمل الحقل لكل صف.
        response = self.client.get(f"/api/cheques/cheques/due/?company={self.company.id}")
        self.assertEqual(response.status_code, 200, response.data)
        for key in ("due_today", "overdue", "due_soon", "under_collection"):
            for row in response.data.get(key, []):
                self.assertIn("bounce_fees_total", row)
        detail = self.client.get(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(Decimal(str(detail.data["bounce_fees_total"])), Decimal("150.00"))
