"""بند ٢٤ — أعمار التأمين تتجاهل ذمة التأمين الافتتاحية.

العيب: `medical_receivables_aging` يقرأ فواتير الزيارة وحدها، فذمم
`InsuranceOpeningReceivable` (مدين 1120 / دائن 3100 لكل مريض وشركة) كانت
غائبة تمامًا من تقرير أعمار التأمين رغم ظهورها في الدفتر — وسنة بلا
فواتير كانت ترجع صفرًا بالكامل بسبب الخروج المبكر.

أرقام السيناريو: ذمة افتتاحية ٧,٠٠٠ — متبقي ٥,٠٠٠ في ٢٠٢٠ و٣,٠٠٠ في
٢٠٢١، والتقرير كان يعطي صفرًا في السنتين.
"""

import datetime
from decimal import Decimal

from accounting.services import period_open_for
from medical.models import InsuranceOpeningReceivable
from medical.services import (
    collect_insurance_opening_receivable,
    create_insurance_opening_receivable,
)
from medical.tests import MedicalBase
from reports.services import medical_receivables_aging


class InsuranceOpeningAgingTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.patient_row = self.patient["id"]
        self.row_date = self._open_day(datetime.timedelta(days=400))
        self.row = self._opening(Decimal("7000"), self.row_date)

    def _open_day(self, back):
        """أقرب يوم مفتوح محاسبيًا قبل (اليوم − back)."""

        day = datetime.date.today() - back
        # الشركة تُنشأ بسنة مالية واحدة، فالبحث يتقدّم للأمام حتى يجد يومًا
        # داخل فترة مفتوحة (420 يومًا تكفي لعبور سنة كاملة).
        for _ in range(420):
            if period_open_for(self.company, day):
                return day
            day += datetime.timedelta(days=1)
        self.fail("لا توجد فترة مفتوحة لهذا الاختبار")
        return day

    def _opening(self, amount, day, company_name="شركة التأمين الأهلية"):
        from medical.models import Patient

        patient = Patient.objects.get(pk=self.patient_row)
        return create_insurance_opening_receivable(
            company=self.company,
            branch=self.branch,
            patient=patient,
            insurance_company=company_name,
            amount=amount,
            as_of_date=day,
        )

    def test_opening_receivable_appears_in_insurance_aging(self):
        aging = medical_receivables_aging(self.company, self.row_date + datetime.timedelta(days=30))
        self.assertEqual(aging["insurance_total"], "7000.00")
        names = [row["partner_name"] for row in aging["insurers"]]
        self.assertIn("شركة التأمين الأهلية", names)
        row = next(r for r in aging["insurers"] if r["partner_name"] == "شركة التأمين الأهلية")
        self.assertEqual(row["total"], "7000.00")

    def test_opening_receivable_is_not_reported_before_its_date(self):
        aging = medical_receivables_aging(self.company, self.row_date - datetime.timedelta(days=1))
        self.assertEqual(aging["insurance_total"], "0.00")
        self.assertEqual(aging["insurers"], [])

    def test_aging_without_any_invoice_still_reports_the_opening(self):
        """الخروج المبكر عند غياب فواتير الزيارة كان يعيد صفرًا ويُسقط الذمة."""
        aging = medical_receivables_aging(self.company, self.row_date + datetime.timedelta(days=10))
        self.assertEqual(aging["total"], "7000.00")

    def test_collection_reduces_the_aging_only_from_its_own_date(self):
        """تحصيل ٤,٠٠٠ بتاريخ لاحق لا يخصم من أعمار تاريخ قبله (٢٤)."""
        collect_day = self.row_date + datetime.timedelta(days=20)
        if not period_open_for(self.company, collect_day):
            collect_day = self.row_date
        collect_insurance_opening_receivable(
            self.row.pk,
            company=self.company,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            payment_date=collect_day,
        )
        before = medical_receivables_aging(self.company, collect_day - datetime.timedelta(days=1))
        self.assertEqual(before["insurance_total"], "7000.00")
        after = medical_receivables_aging(self.company, collect_day)
        self.assertEqual(after["insurance_total"], "3000.00")

    def test_settled_and_reversed_openings_are_excluded(self):
        self.row.status = InsuranceOpeningReceivable.Status.SETTLED
        self.row.save(update_fields=("status",))
        aging = medical_receivables_aging(self.company, self.row_date + datetime.timedelta(days=30))
        self.assertEqual(aging["insurance_total"], "0.00")
