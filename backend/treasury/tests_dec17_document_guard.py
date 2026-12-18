"""مراجعة 16/12 — القسم ١ بند ٥ (الجزء الباقي): مستندات بلا حقل عكس كانت حركتها تُعكس من الخزينة.

سلفة موظف 2,000 صُرفت: صندوق 8,000 و1150 مدين 2,000 والسلفة نشطة. عكس
حركة الصرف من شاشة الخزينة كان ينجح، فيرجع الصندوق 10,000 ويبقى 1150
صفرًا، والسلفة نشطة بمستحق 2,000 ومربوطة بحركة معكوسة، وإعادة صرفها
مرفوضة («تم صرف هذه السلفة من قبل») — مستند قائم بلا أثر دفتري.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeLoan
from hr.services import disburse_loan
from hr.tests import HrTestBase

from .models import TreasuryTransaction
from .services import post_treasury_transaction, reverse_treasury_transaction


class DocumentOwnedReversalGuardTests(HrTestBase):
    def _loan(self):
        employee = self._employee()
        return EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-GUARD",
            issue_date=datetime.date(2026, 1, 1),
            principal=Decimal("2000"),
            installment_count=2,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("2000"),
        )

    def test_employee_loan_transaction_cannot_be_reversed_from_treasury(self):
        # التمويل هنا بتاريخ ماضي مقصود: حارس «لا تاريخ مستقبلي» في صرف السلفة
        # بيرفض أي صرف بعد النهارده، والتمويل المشترك (_fund) تاريخه 2027-01-01.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        loan = self._loan()
        txn, _installments = disburse_loan(
            # حارس التواريخ المستقبلية بيرفض الصرف بتاريخ لسه ما جاء؛
            # الغرض هنا حارس العكس، فالتاريخ بقى في الماضي.
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2026, 1, 2),
        )

        with self.assertRaisesMessage(ValueError, "اعكس أو ألغِ المستند"):
            reverse_treasury_transaction(txn, created_by=self.user)

        loan.refresh_from_db()
        # المستند والحركة كما هما: لا مستند قائم بحركة معكوسة.
        self.assertIsNotNone(loan.disbursement_transaction_id)
        self.assertEqual(loan.status, EmployeeLoan.Status.ACTIVE)
        self.assertEqual(loan.outstanding_balance, Decimal("2000.00"))
