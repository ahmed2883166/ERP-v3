"""مقاصة OFFSET متأخرة القرار لا تستهلك الرصيد الدائن مرتين (VAT #2 الحرج).

السيناريو من مراجعة ١٨ ديسمبر: يناير 1,400 مستحقة غير مسددة، مدخلات
فبراير 1,400 صفّرت 2100، ثم أُقفل يناير مقابل الرصيد الدائن (OFFSET بلا
نقدية) **بعد** إنشاء إقرار فبراير.

قبل الإصلاح: افتتاحي مارس كان يُحتسب فيه إقرار يناير مستحقًا كاملًا
(لأن قرار المقاصة وقع بعد نهاية فبراير)، بينما إقرار فبراير سبق أن
استهلك الرصيد الدائن نفسه: صافي مارس 0 بدل 1,400، ومجموع صوافي الإقرارات
لا يساوي رصيد 2100 — 1,400 في الدفتر بلا إقرار يطالب به.

بعد الإصلاح: الإقرار المقفل OFFSET يُستبعد من الافتتاحي مهما تأخر قرار
المقاصة، فصافي مارس 1,400 وتُطابق الإقرارات الدفتر.
"""

import datetime
from decimal import Decimal

from tax.models import VatReturn
from tax.services import create_vat_return, settle_vat_return_by_offset, submit_vat_return
from tax.tests_dec18_vat_opening_balance import (
    FEB_END,
    FEB_START,
    MAR_END,
    MAR_START,
    VatOpeningBalanceTests,
)


class LateOffsetDecisionTests(VatOpeningBalanceTests):
    def _scenario(self):
        # يناير: 1,400 مستحقة معلنة (غير مسددة).
        self._prior_return()
        # فبراير: مدخلات 1,400 تصفّر 2100، والإقرار يُنشأ ويُقدَّم.
        self._input(Decimal("1400"), datetime.date(2026, 2, 10))
        feb = create_vat_return(self.company, FEB_START, FEB_END, user=self.user)
        submit_vat_return(feb, user=self.user)
        feb.refresh_from_db()
        # قرار المقاصة متأخر: بعد إقرار فبراير.
        jan = VatReturn.objects.get(company=self.company, period_start=datetime.date(2026, 1, 1))
        settle_vat_return_by_offset(jan, reason="رصيد دائن من عكس فاتورة", user=self.user)
        jan.refresh_from_db()
        # مارس: مخرجات 1,400.
        self._accrue(Decimal("1400"), datetime.date(2026, 3, 10))
        mar = create_vat_return(self.company, MAR_START, MAR_END, user=self.user)
        return jan, feb, mar

    def test_march_declares_the_output_tax_once(self):
        jan, feb, mar = self._scenario()
        self.assertEqual(jan.status, VatReturn.Status.OFFSET)
        # إقرار فبراير سبق قرار المقاصة: صافي سالب 1,400 كما هو (لا يُعاد كتابته).
        self.assertEqual(Decimal(feb.net_payable), Decimal("-1400"))
        # مارس لا يستهلك الرصيد الدائن مرة ثانية.
        self.assertEqual(Decimal(mar.opening_balance), Decimal("0"))
        self.assertEqual(Decimal(mar.net_payable), Decimal("1400"))

    def test_declarations_reconcile_with_ledger(self):
        """مجموع صوافي الإقرارات = رصيد 2100 (لا رصيد بلا إقرار يطالب به)."""
        jan, feb, mar = self._scenario()
        declared = sum((Decimal(r.net_payable) for r in (jan, feb, mar)), Decimal("0"))
        self.assertEqual(declared, self._ledger(MAR_END))
