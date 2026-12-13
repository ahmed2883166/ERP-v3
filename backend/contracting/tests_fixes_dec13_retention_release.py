"""بند 6: محجوز مقاول الباطن لا يُصرف.

المحجوز يُحتجز على 2300 عند اعتماد الشهادة أو عند الدفعة، ولا توجد دالة
لصرفه بعد انتهاء فترة الضمان — فيبقى التزامًا دائمًا في الدفاتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from contracting.models import Subcontractor, SubcontractorContract, SubcontractorRetentionRelease
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    release_subcontractor_retention,
    subcontractor_retention_held,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), D("0"))
    credit = sum((line.credit for line in lines), D("0"))
    return (debit - credit).quantize(D("0.01"))


class SubcontractorRetentionReleaseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=D("500000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        from contracting.models import Project

        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج", client=self.customer, status="ACTIVE"
        )
        sub = Subcontractor.objects.create(company=self.company, supplier=self.supplier, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-1",
            title="أعمال",
            amount=D("200000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def _approved_certificate(self, amount="10000"):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 6, 15),
            amount=D(amount),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        certificate.refresh_from_db()
        return certificate

    def test_retention_is_held_then_released(self):
        certificate = self._approved_certificate()
        self.assertEqual(certificate.retention_amount, D("1000.00"))
        self.assertEqual(gl_balance(self.company, "2300"), D("-1000.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("1000.00"))
        release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=datetime.date(YEAR, 12, 1),
            amount=D("1000"),
            notes="انتهاء فترة الضمان",
            user=self.user,
        )
        self.assertIsInstance(release, SubcontractorRetentionRelease)
        # 2300 يُقفل تمامًا، والنقد يخرج من الخزينة بالمبلغ نفسه.
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))
        # النقد خرج من الخزينة: 500,000 تمويل − 1,000 صرف المحجوز.
        self.assertEqual(gl_balance(self.company, "1000"), D("499000.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("0.00"))

    def test_release_above_held_is_refused(self):
        self._approved_certificate()
        with self.assertRaisesMessage(ValueError, "يتجاوز المحجوز القائم"):
            release_subcontractor_retention(
                company=self.company,
                contract=self.contract,
                treasury_account=self.cash,
                release_date=datetime.date(YEAR, 12, 1),
                amount=D("1001"),
                user=self.user,
            )
        self.assertEqual(gl_balance(self.company, "2300"), D("-1000.00"))

    def test_partial_release_then_second_release(self):
        self._approved_certificate()
        release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=datetime.date(YEAR, 11, 1),
            amount=D("400"),
            user=self.user,
        )
        self.assertEqual(subcontractor_retention_held(self.contract), D("600.00"))
        with self.assertRaisesMessage(ValueError, "يتجاوز المحجوز القائم"):
            release_subcontractor_retention(
                company=self.company,
                contract=self.contract,
                treasury_account=self.cash,
                release_date=datetime.date(YEAR, 12, 1),
                amount=D("700"),
                user=self.user,
            )
        release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=datetime.date(YEAR, 12, 1),
            amount=D("600"),
            user=self.user,
        )
        self.assertEqual(gl_balance(self.company, "2300"), D("0.00"))
