"""بند ٢١٨ — تقرير ضريبة كسب العمل: توزيع الدورة المتداخلة على شهورها.

دورة ١٥/١٢–١٤/١ كانت تظهر بضريبتها **كاملة** في تقرير ديسمبر وتقرير
يناير معًا (٥٠٠ في الشهرين = ١٠٠٠ لمصلحة ٥٠٠). المطلوب: توزيع بأيام
الفترة على الشهور، ودورة عُكس قيدها لا تُعدّ إطلاقًا.

الاختباران الأول والثاني كانا يفشلان على الرأس قبل الإصلاح (١٬١٨٥ مقابل
٥٩٢٫٥٠، والدورة المعكوسة ظاهرة في التقرير).
"""

import datetime
from decimal import Decimal

from accounting.services import reverse_journal
from hr.models import PayrollCycle
from hr.services import post_payroll_cycle

from .services import payroll_tax
from .tests_tax import TaxReportBase

DEC_2026 = (datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))
JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
# دورة عابرة للسنة: ١٧ يومًا في ديسمبر + ١٤ يومًا في يناير (٣١ يومًا).
OVERLAP = (datetime.date(2026, 12, 15), datetime.date(2027, 1, 14))


class OverlappingCycleTaxTests(TaxReportBase):
    def _overlapping_cycle(self):
        self._employee("E218", "10000", insurance_wage="10000")
        return self._cycle(period=OVERLAP)

    def test_the_tax_of_an_overlapping_cycle_is_split_across_its_months(self):
        self._overlapping_cycle()
        december = payroll_tax(self.company, *DEC_2026)
        january = payroll_tax(self.company, *JAN_2027)
        dec_tax = sum((Decimal(row["tax"]) for row in december["rows"]), Decimal("0"))
        jan_tax = sum((Decimal(row["tax"]) for row in january["rows"]), Decimal("0"))
        total = Decimal(december["totals"]["tax"]) + Decimal(january["totals"]["tax"])

        self.assertGreater(dec_tax, Decimal("0"), "ديسمبر لازم ياخد نصيبه من ضريبة الدورة")
        self.assertGreater(jan_tax, Decimal("0"))
        # المجموع = ضريبة الدورة مرة واحدة، لا مرتين.
        cycle_tax = Decimal(self._cycle_tax())
        self.assertAlmostEqual(total, cycle_tax, delta=Decimal("0.02"))
        self.assertAlmostEqual(dec_tax, cycle_tax * Decimal("17") / Decimal("31"), delta=Decimal("0.02"))
        self.assertAlmostEqual(jan_tax, cycle_tax * Decimal("14") / Decimal("31"), delta=Decimal("0.02"))
        self.assertEqual(december["rows"][0]["month"], "2026-12")
        self.assertEqual(january["rows"][0]["month"], "2027-01")

    def test_a_reversed_cycle_is_not_reported(self):
        cycle = self._overlapping_cycle()
        post_payroll_cycle(cycle.pk, actor=self.user)
        cycle.refresh_from_db()
        self.assertIsNotNone(cycle.journal_entry_id)
        reverse_journal(cycle.journal_entry, created_by=self.user)

        result = payroll_tax(self.company, *JAN_2027)
        self.assertEqual(result["rows"], [], "دورة عُكس قيدها ليست ضريبة قائمة")
        self.assertEqual(Decimal(result["totals"]["tax"]), Decimal("0.00"))

    def _cycle_tax(self):
        """ضريبة الدورة من سطورها المخزنة — المرجع الذي يجب أن يتوزع."""
        cycle = PayrollCycle.objects.filter(company=self.company).order_by("-id").first()
        total = Decimal("0")
        for result in cycle.results.prefetch_related("lines"):
            for line in result.lines.all():
                if (line.calculation_snapshot or {}).get("method") == "progressive_tax":
                    total += line.amount
        return total
