"""بند ١٣ (مسح الموديولات): قيد عكس الحركة الأجنبية له نوع مصدره الخاص.

قيد العكس كان يُرحّل بنفس `journal_source_type="treasury_fx"`، فلا يمكن
التمييز بين قيد القبض/الصرف الأصلي وقيد عكسه — لا في التقارير ولا في
تتبّع المصدر.
"""

from accounting.models import JournalEntry

from .tests_fix1_realized_fx_receipt import RealizedFxOnReceiptTests
from .services import reverse_treasury_fx


class FxReversalSourceTypeTests(RealizedFxOnReceiptTests):
    def test_reversal_entry_has_its_own_source_type(self):
        doc = self._receipt()
        original = JournalEntry.objects.get(
            source_type="treasury_fx", source_id=str(doc.pk), status=JournalEntry.Status.POSTED
        )
        reversed_doc = reverse_treasury_fx(doc, created_by=self.user)
        reversal = JournalEntry.objects.get(source_type="treasury_fx_reversal", source_id=str(doc.pk))
        # القيدان منفصلان بنوعي مصدرهما، والعكس مرآة الأصل مبلغًا.
        self.assertNotEqual(reversal.pk, original.pk)
        self.assertEqual(
            sum(line.debit for line in reversal.lines.all()),
            sum(line.credit for line in original.lines.all()),
        )
        self.assertEqual(reversed_doc.status, "REVERSED")
