"""بند ١٤ (تقرير ١٦ ديسمبر): قيد يدوي على 2100 داخل فترة VAT لا يدخل الإقرار.

المخرجات/المدخلات تُحسب من المستندات، والافتتاحي يضم قيود الإقرار
(سداد/استرداد/تسوية) داخل الفترة فقط. فقيد يدوي دائن 2100 (تسوية
ضريبية مشروعة) كان يبقى خارج الإقرار تمامًا: لا في المخرجات ولا في
الافتتاحي، فيظل ٢٠٠ دائنًا في 2100 بعد تسوية الإقرار بلا تفسير في أي
إقرار. الإصلاح: حركات 2100 داخل الفترة التي لا تفسّرها المستندات ولا
قيود الإقرار تدخل الإقرار كسطر صريح، فيصفّر التسويةُ الحسابَ كاملًا.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, post_journal
from tax.services import create_vat_return, vat_preview
from tax.tests import VatReturnTests


class VatOtherMovementsTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)

    _post_purchase = VatReturnTests._post_purchase

    def _manual_credit(self, amount="200", day=None):
        return post_journal(
            company=self.company,
            entry_date=day or self.today,
            description="تسوية ضريبية يدوية — اختبار",
            lines=[
                {"account": get_or_create_account(self.company, "5990"), "debit": Decimal(amount)},
                {"account": get_or_create_account(self.company, "2100"), "credit": Decimal(amount)},
            ],
            source_type="",
        )

    def test_manual_entry_inside_period_enters_the_return(self):
        self._manual_credit("200")
        preview = vat_preview(self.company, self.month_start, self.month_end)
        self.assertEqual(Decimal(preview["other_movements"]), Decimal("200.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("200.00"))

    def test_stored_return_carries_other_movements(self):
        self._manual_credit("200")
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.other_movements, Decimal("200.00"))
        self.assertEqual(vat.net_payable, Decimal("200.00"))

    def test_document_tax_alone_leaves_no_other_movements(self):
        self._post_purchase()
        vat = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(vat.other_movements, Decimal("0.00"))
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
