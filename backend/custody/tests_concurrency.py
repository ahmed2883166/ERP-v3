"""صرف عهدتين متزامنتين لنفس الموظف: واحدة تنجح والأخرى تُرفض.

الحماية مزدوجة: قفل صف الموظف في issue_custody يسلسل الطلبين،
والقيد الفريد المشروط uq_custody_one_open_per_employee خط دفاع أخير.
"""

import datetime
import threading
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase, override_settings

from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from custody.models import Custody
from custody.services import issue_custody
from custody.tests import make_company
from hr.models import Employee
from treasury.models import TreasuryAccount, TreasuryTransaction


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodyIssueConcurrencyTests(TransactionTestCase):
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
        self.employee = Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
        )

    def test_concurrent_issue_one_succeeds_one_refused(self):
        results = []

        def worker():
            try:
                employee = Employee.objects.get(pk=self.employee.pk)
                cash = TreasuryAccount.objects.get(pk=self.cash.pk)
                custody = issue_custody(
                    company=self.company,
                    employee=employee,
                    amount=Decimal("5000"),
                    purpose="مشتريات",
                    treasury_account=cash,
                    issue_date=datetime.date(2027, 1, 5),
                    created_by=self.user,
                )
                results.append(("ok", custody.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIn("عهدة مفتوحة بالفعل", errs[0][1])
        # عهدة مفتوحة واحدة وحركة صرف خزينة واحدة فقط.
        self.assertEqual(Custody.objects.filter(employee=self.employee, status=Custody.Status.OPEN).count(), 1)
        self.assertEqual(
            TreasuryTransaction.objects.filter(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT).count(),
            1,
        )

    def test_db_constraint_blocks_second_open_custody_directly(self):
        Custody.objects.create(
            company=self.company,
            employee=self.employee,
            amount=Decimal("5000"),
            purpose="أولى",
            issue_date=datetime.date(2027, 1, 5),
            treasury_account=self.cash,
            status=Custody.Status.OPEN,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Custody.objects.create(
                    company=self.company,
                    employee=self.employee,
                    amount=Decimal("3000"),
                    purpose="ثانية",
                    issue_date=datetime.date(2027, 1, 6),
                    treasury_account=self.cash,
                    status=Custody.Status.PARTIALLY_SETTLED,
                )
        # المغلقة لا تمنع عهدة جديدة.
        Custody.objects.filter(employee=self.employee).update(status=Custody.Status.CLOSED)
        Custody.objects.create(
            company=self.company,
            employee=self.employee,
            amount=Decimal("3000"),
            purpose="بعد الإغلاق",
            issue_date=datetime.date(2027, 1, 7),
            treasury_account=self.cash,
            status=Custody.Status.OPEN,
        )

    def test_sequential_second_issue_refused_with_arabic_error(self):
        issue_custody(
            company=self.company,
            employee=self.employee,
            amount=Decimal("5000"),
            purpose="أولى",
            treasury_account=self.cash,
            issue_date=datetime.date(2027, 1, 5),
            created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            issue_custody(
                company=self.company,
                employee=self.employee,
                amount=Decimal("3000"),
                purpose="ثانية",
                treasury_account=self.cash,
                issue_date=datetime.date(2027, 1, 6),
                created_by=self.user,
            )
