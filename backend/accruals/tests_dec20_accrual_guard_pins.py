"""تثبيت حرّاس المستحقات (بند ٢٣ — غير قابل للتكرار، الحرّاس سليمة).

دفع مستحق → عكس الدفعة → إعادة الدفع: لا تضاعف على 2120 ولا رفض كاذب،
والاستحقاق المعكوس يرفض إعادة الجدولة (حارس صح لا كاذب).
"""

import datetime
from decimal import Decimal

from accruals.services import (
    pay_accrual,
    record_accrual,
    reverse_accrual,
    reverse_accrual_payment,
    set_accrual_installments,
)

from .tests import AccrualsTestBase, gl_balance


class AccrualGuardPinTests(AccrualsTestBase):
    def _accrual(self):
        return record_accrual(
            company=self.company,
            expense_account=self.exp6000,
            amount=Decimal("8000"),
            description="مستحق حرّاس",
            due_date=datetime.date(2026, 3, 1),
            record_date=datetime.date(2026, 1, 1),
            created_by=self.user,
        )

    def test_pay_reverse_repay_does_not_double(self):
        accrual = self._accrual()
        payment = pay_accrual(
            accrual,
            treasury_account=self.cash,
            amount=Decimal("8000"),
            payment_date=datetime.date(2026, 1, 5),
            created_by=self.user,
        )
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0.00"), "الدفع الكامل يفرّغ الالتزام")

        reverse_accrual_payment(payment.pk, actor=self.user)
        accrual.refresh_from_db()
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-8000.00"), "عكس الدفعة يعيد الالتزام كاملًا")
        self.assertNotEqual(accrual.status, "REVERSED")

        pay_accrual(
            accrual,
            treasury_account=self.cash,
            amount=Decimal("8000"),
            payment_date=datetime.date(2026, 1, 6),
            created_by=self.user,
        )
        accrual.refresh_from_db()
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0.00"), "إعادة الدفع مرة واحدة فقط")
        self.assertEqual(accrual.status, "PAID")

    def test_reversed_accrual_refuses_rescheduling(self):
        accrual = self._accrual()
        set_accrual_installments(
            accrual,
            [
                {"due_date": datetime.date(2026, 2, 1), "amount": Decimal("4000")},
                {"due_date": datetime.date(2026, 3, 1), "amount": Decimal("4000")},
            ],
            actor=self.user,
        )
        reverse_accrual(accrual.pk, actor=self.user)
        accrual.refresh_from_db()
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0.00"))
        with self.assertRaisesMessage(Exception, "استحقاق معكوس"):
            set_accrual_installments(
                accrual, [{"due_date": datetime.date(2026, 2, 1), "amount": Decimal("8000")}], actor=self.user
            )
