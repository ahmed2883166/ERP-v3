"""دورة حجز ضمان مقاول الباطن كاملة + تقرير التزامات مقاولي الباطن.

الدورة: شهادة معتمدة (مدين 6300 / دائن 2000 بالصافي + دائن 2300 بالمحجوز)
→ دفع الصافي → صرف المحجوز → عكس الصرف → المحجوز يرجع للرصيد المتاح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    reverse_subcontractor_payment,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    release_subcontractor_retention,
    reverse_subcontractor_retention_release,
    subcontractor_retention_held,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from reports.services import subcontractor_payables_report
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal
YEAR = 2026


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), D("0"))
    credit = sum((line.credit for line in lines), D("0"))
    return (debit - credit).quantize(D("0.01"))


class SubcontractorRetentionCycleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=D("100000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع الضمان")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد ضمان",
            amount=D("10000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.day = datetime.date(YEAR, 3, 10)

    def test_payment_reversal_waits_for_retention_release_reversal(self):
        from treasury.models import TreasuryTransaction

        payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=self.day,
            amount=D("950"),
            retention_held=D("50"),
            user=self.user,
        )
        release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=self.day,
            amount=D("50"),
            user=self.user,
        )
        count = TreasuryTransaction.objects.filter(company=self.company).count()
        self.cash.refresh_from_db()
        before = self.cash.current_balance
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))

        with self.assertRaisesMessage(ValueError, release.display_number):
            reverse_subcontractor_payment(payment.pk, company=self.company, actor=self.user)

        payment.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(payment.status, payment.Status.POSTED)
        self.assertIsNone(payment.reversal_transaction_id)
        self.assertEqual(self.cash.current_balance, before)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), count)
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))

        reverse_subcontractor_retention_release(release.pk, company=self.company, actor=self.user)
        reverse_subcontractor_payment(payment.pk, company=self.company, actor=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("100000.00"))
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))
        self.assertEqual(gl_balance(self.company, "6300"), D("0.00"))

    def test_later_retention_does_not_fund_an_earlier_release_after_reversal(self):
        def pay(day):
            return create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=self.contract,
                treasury_account=self.cash,
                payment_date=day,
                amount=D("950"),
                retention_held=D("50"),
                user=self.user,
            )

        payment = pay(self.day)
        release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=self.day + datetime.timedelta(days=1),
            amount=D("50"),
            user=self.user,
        )
        later_payment = pay(self.day + datetime.timedelta(days=2))
        self.assertEqual(subcontractor_retention_held(self.contract), D("50.00"))
        with self.assertRaisesMessage(ValueError, release.display_number):
            reverse_subcontractor_payment(payment.pk, company=self.company, actor=self.user)

        reverse_subcontractor_payment(later_payment.pk, company=self.company, actor=self.user)
        self.assertEqual(subcontractor_retention_held(self.contract), D("0.00"))

    def test_full_cycle_including_reversal_returns_the_retention(self):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.day,
            amount=D("4000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        certificate.refresh_from_db()
        # 10% محجوز: 400 على 2300، والصافي 3,600 على 2000.
        self.assertEqual(certificate.retention_amount, D("400.00"))
        self.assertEqual(gl_balance(self.company, "2300"), D("-400.00"))
        self.assertEqual(gl_balance(self.company, "2000"), D("-3600.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("400.00"))

        payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=self.day,
            amount=D("3600"),
            certificate=certificate,
            user=self.user,
        )
        self.assertEqual(payment.amount, D("3600.00"))
        # الذمة سُدّدت والمحجوز باقٍ.
        self.assertEqual(gl_balance(self.company, "2000"), D("0.00"))
        self.assertEqual(gl_balance(self.company, "2300"), D("-400.00"))

        release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=self.day,
            amount=D("400"),
            user=self.user,
        )
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("0.00"))

        reverse_subcontractor_retention_release(release.pk, company=self.company, actor=self.user)
        release.refresh_from_db()
        self.assertEqual(release.status, release.Status.REVERSED)
        # العكس يعيد المحجوز للرصيد المتاح وللأستاذ.
        self.assertEqual(gl_balance(self.company, "2300"), D("-400.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("400.00"))
        with self.assertRaisesMessage(ValueError, "معكوس بالفعل"):
            reverse_subcontractor_retention_release(release.pk, company=self.company, actor=self.user)

    def test_report_lists_subcontractor_payables_separately(self):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.day,
            amount=D("4000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        payload = subcontractor_payables_report(self.company)
        self.assertEqual(payload["count"], 1)
        row = payload["rows"][0]
        self.assertEqual(row["contract_id"], self.contract.pk)
        self.assertEqual(row["outstanding"], "6000.00")
        self.assertEqual(row["retention_held"], "400.00")
        self.assertTrue(payload["read_only"])
        resp = self.client.get("/api/reports/subcontractor-payables/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1)

    def test_reversal_entries_carry_the_original_document_branch(self):
        """قيد عكس دفعة مقاول الباطن بنفس فرع الأصل — تقارير الفرع لا تختلف."""
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.day,
            amount=D("4000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=self.day,
            amount=D("3600"),
            certificate=certificate,
            user=self.user,
        )
        original_branch = payment.treasury_transaction.journal_entry.branch_id
        self.assertEqual(original_branch, self.branch.pk)
        reverse_subcontractor_payment(payment.pk, company=self.company, actor=self.user)
        payment.refresh_from_db()
        counter_branch = payment.reversal_transaction.journal_entry.branch_id
        self.assertEqual(counter_branch, original_branch, "قيد العكس يجب أن يحمل فرع المستند الأصلي")
        # رصيد الفرع لـ2000 يعود كما كان قبل الدفعة (الذمة 3,600).
        from accounting.models import JournalLine

        branch_balance = sum(
            (
                line.credit - line.debit
                for line in JournalLine.objects.filter(
                    entry__company=self.company,
                    entry__branch_id=self.branch.pk,
                    entry__status__in=("POSTED", "REVERSED"),
                    account__code="2000",
                )
            ),
            D("0"),
        )
        self.assertEqual(branch_balance, D("3600.00"))


class RetentionReleaseTreasuryReversalTests(SubcontractorRetentionCycleTests):
    """عكس حركة خزينة الصرف من المسار العام: المتاح يرجع كاملًا.

    محجوز 10,000 → صرف 4,000 → عكس حركة الصرف → المتاح 10,000 لا 6,000.
    """

    def test_generic_treasury_reversal_returns_the_held_amount(self):
        from accounting.services import reverse_journal

        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.day,
            amount=D("10000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        self.assertEqual(subcontractor_retention_held(self.contract), D("1000.00"))
        release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=self.day,
            amount=D("400"),
            user=self.user,
        )
        self.assertEqual(subcontractor_retention_held(self.contract), D("600.00"))
        # عكس حركة الخزينة من مسارها العام (لا عبر المستند).
        reverse_journal(release.treasury_transaction.journal_entry, created_by=self.user)
        self.assertEqual(subcontractor_retention_held(self.contract), D("1000.00"))
        self.assertEqual(gl_balance(self.company, "2300"), D("-1000.00"))


class GeneralTreasuryBranchTests(SubcontractorRetentionCycleTests):
    """خزينة عامة بلا فرع + مستند على فرع مشروع: الحركة تاخد فرع المستند.

    post_treasury_transaction تاخد فرع الخزينة لما مفيش فرع صريح، فالخلل
    يظهر فقط مع خزينة عامة: الحركة تُسجَّل بلا فرع فتَسقط من تقارير فرع
    المشروع رغم أن المستند عليه.
    """

    def _general_cash(self):
        general = TreasuryAccount.objects.create(
            company=self.company,
            branch=None,
            name="خزينة عامة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=general,
            kind="RECEIPT",
            amount=D("100000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="تمويل الخزينة العامة",
            created_by=self.user,
        )
        return general

    def test_direct_expense_on_a_project_branch_keeps_its_branch(self):
        from contracting.services import create_direct_expense

        general = self._general_cash()
        expense = create_direct_expense(
            company=self.company,
            branch=self.branch,
            project=self.project,
            treasury_account=general,
            description="مصروف مباشر على فرع المشروع",
            amount=D("500"),
            expense_date=self.day,
            user=self.user,
        )
        self.assertIsNone(general.branch_id, "الخزينة عامة بلا فرع")
        self.assertEqual(expense.treasury_transaction.journal_entry.branch_id, self.branch.pk)

    def test_reversal_of_a_general_treasury_payment_keeps_the_document_branch(self):
        general = self._general_cash()
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.day,
            amount=D("4000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=general,
            payment_date=self.day,
            amount=D("3600"),
            certificate=certificate,
            user=self.user,
        )
        self.assertEqual(payment.treasury_transaction.journal_entry.branch_id, self.branch.pk)
        reverse_subcontractor_payment(payment.pk, company=self.company, actor=self.user)
        payment.refresh_from_db()
        self.assertEqual(payment.reversal_transaction.journal_entry.branch_id, self.branch.pk)
