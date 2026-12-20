"""بند ٢/٧ — عكس قيد التسوية اليدوية وإقرار القيمة المضافة (١٧ ديسمبر).

عكس قيد التسوية اليدوية وحده كان يترك الإقرار «مسوَّى» بقيد تسوية على صافي
1,500 بينما الدفتر صار 1,400. القاعدة: قيد التسوية اليدوية لا يُعكس منفردًا
من اليومية.

**تغيير سلوك مقصود — ٢٠ ديسمبر ٢٠٢٦ (قرار المالك):** عكس السداد يردّ النقد
ويفتح الإقرار للتسوية من جديد، ولا يمسّ التسوية اليدوية ولا صافي الإقرار —
كلاهما جزء من الإقرار **المقدَّم** للمصلحة ولا يتغيّر بأثر رجعي. التصحيح
يكون بإقرار معدّل أو تسوية الشهر التالي. (قبل هذا التاريخ كان العكس يصفّر
التسوية اليدوية ويعكس قيدها ويغيّر الصافي.)
"""

from decimal import Decimal

from accounting.models import JournalEntry
from accounting.services import reverse_journal
from tax.services import create_vat_return, settle_vat_return, submit_vat_return
from tax.tests import VatReturnTests


class VatAdjustmentReversalTests(VatReturnTests):
    def _settled_return_with_adjustment(self):
        self._post_purchase(unit_cost="1000", tax_rate="14")
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        vat.adjustment = Decimal("1000")
        vat.adjustment_reason = "تسوية جرد ضريبي"
        vat.save(update_fields=["adjustment", "adjustment_reason"])
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.month_end,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        return vat

    def test_adjustment_journal_cannot_be_reversed_alone(self):
        vat = self._settled_return_with_adjustment()
        adjustment_entry = (
            JournalEntry.objects.filter(company=self.company, source_type="vat_adjustment", source_id=str(vat.pk))
            .order_by("id")
            .first()
        )
        with self.assertRaisesMessage(ValueError, "التسوية اليدوية"):
            reverse_journal(adjustment_entry, created_by=self.user)
        adjustment_entry.refresh_from_db()
        self.assertEqual(adjustment_entry.status, JournalEntry.Status.POSTED)

    def test_reversing_the_settlement_keeps_the_declared_adjustment(self):
        """تغيير سلوك ٢٠ ديسمبر: الإقرار المقدَّم ما يتغيّرش رقمه بأثر رجعي."""
        vat = self._settled_return_with_adjustment()
        declared_net = vat.net_payable
        self.assertEqual(declared_net, Decimal("860.00"))
        resp = self.client.post(f"/api/tax/vat-returns/{vat.pk}/reverse_settlement/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertEqual(vat.adjustment, Decimal("1000"))
        self.assertEqual(vat.adjustment_reason, "تسوية جرد ضريبي")
        self.assertEqual(vat.net_payable, declared_net)
        adjustment_entry = (
            JournalEntry.objects.filter(company=self.company, source_type="vat_adjustment", source_id=str(vat.pk))
            .order_by("id")
            .first()
        )
        self.assertEqual(adjustment_entry.status, JournalEntry.Status.POSTED)

    def test_settlement_movement_cannot_be_reversed_from_the_treasury_screen(self):
        from treasury.models import TreasuryTransaction
        from treasury.services import reverse_treasury_transaction

        vat = self._settled_return_with_adjustment()
        txn = TreasuryTransaction.objects.get(journal_entry_id=vat.settlement_entry_id)
        with self.assertRaisesMessage(ValueError, "إقرار القيمة المضافة"):
            reverse_treasury_transaction(txn, created_by=self.user)
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)

    def test_return_can_be_settled_again_after_the_reversal(self):
        vat = self._settled_return_with_adjustment()
        self.client.post(f"/api/tax/vat-returns/{vat.pk}/reverse_settlement/", {}, format="json")
        vat.refresh_from_db()
        # الصافي كما أُعلن (860) والرصيد في 2100 رجع 860، فالإقرار يُسوَّى
        # من جديد بالصافي المقدَّم نفسه — بلا إعادة كتابة رقم الإقرار.
        self.assertEqual(vat.net_payable, Decimal("860.00"))
        settled = settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.month_end,
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertIsNotNone(settled.settlement_entry_id)
