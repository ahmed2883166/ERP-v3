"""fixes13d: مواعيد أقساط السلفة آمنة عند نهاية الشهر.

الصرف 31 يناير كان يرفع ValueError عند إنشاء 31 فبراير فيتراجع
الصرف كله. المواعيد تُقيَّد بنهاية الشهر القصير ويعود اليوم الأصلي
بعده: 31 يناير ← 28/29 فبراير ← 31 مارس.

وبند 18/12 M-050: أول قسط بعد شهر من الصرف لا في يوم الصرف نفسه،
فالمواعيد هنا كلها متأخرة شهرًا عن تاريخ الصرف.
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from core.services import create_fiscal_year
from hr.models import EmployeeLoan
from hr.services import disburse_loan
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2028, 6, 30))
class LoanDueDateMonthEndTests(HrTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        create_fiscal_year(cls.company, 2026)
        create_fiscal_year(cls.company, 2028)

    def _disburse(self, reference, issue_date, count=4):
        emp = self._employee(code=f"E-{reference}")
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference=reference,
            issue_date=issue_date,
            principal=Decimal("4000"),
            installment_count=count,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("4000"),
        )
        # الأقساط تبدأ بعد شهر من تاريخ الصرف الفعلي؛ هنا الصرف في تاريخ
        # الإصدار نفسه حتى يختبر تقييد نهاية الشهر من ذلك اليوم.
        _txn, created = disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            confirm_negative_treasury=True,
            disbursement_date=issue_date,
        )
        return [row.due_date for row in created]

    def test_january_31_clamps_february_and_restores_march(self):
        dues = self._disburse("L-JAN31", datetime.date(2027, 1, 31))
        self.assertEqual(
            dues,
            [
                datetime.date(2027, 2, 28),
                datetime.date(2027, 3, 31),
                datetime.date(2027, 4, 30),
                datetime.date(2027, 5, 31),
            ],
        )

    def test_october_31_crosses_year_end(self):
        dues = self._disburse("L-OCT31", datetime.date(2026, 10, 31))
        self.assertEqual(
            dues,
            [
                datetime.date(2026, 11, 30),
                datetime.date(2026, 12, 31),
                datetime.date(2027, 1, 31),
                datetime.date(2027, 2, 28),
            ],
        )

    def test_leap_year_february_29(self):
        dues = self._disburse("L-LEAP", datetime.date(2028, 1, 31), count=3)
        self.assertEqual(
            dues,
            [
                datetime.date(2028, 2, 29),
                datetime.date(2028, 3, 31),
                datetime.date(2028, 4, 30),
            ],
        )
