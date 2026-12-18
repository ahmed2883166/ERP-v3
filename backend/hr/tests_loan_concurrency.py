"""صرف سلفة متزامن: حركة خزينة واحدة وجدول أقساط واحد."""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase, override_settings

from accounting.services import get_account
from core.services import create_fiscal_year
from hr.models import Employee, EmployeeLoan, LoanInstallment
from hr.services import disburse_loan
from hr.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanDisburseConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2027)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        # تمويل دفتري حتى لا يرفض تحذير الخزينة السالبة الصرف.
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 1),
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )
        employee = Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
        )
        self.loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-CONC",
            issue_date=datetime.date(2027, 1, 10),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("0"),
        )

    def test_concurrent_disburse_one_movement_one_schedule(self):
        results = []

        def worker():
            try:
                loan = EmployeeLoan.objects.get(pk=self.loan.pk)
                txn, _ = disburse_loan(loan, self.cash, actor=self.user, disbursement_date=loan.issue_date)
                results.append(("ok", txn.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(
            TreasuryTransaction.objects.filter(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT).count(),
            1,
        )
        self.assertEqual(LoanInstallment.objects.filter(loan=self.loan).count(), 6)
