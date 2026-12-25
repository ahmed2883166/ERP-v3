"""بند ٢٣٨ — المستحق الدفتري لعقد مقاول باطن من رصيد 2000.

قبل الإصلاح كان الرقم الوحيد المتاح تعاقديًا (قيمة العقد − المعتمد): عقد
١٠٠٬٠٠٠ بشهادة ٣٠٬٠٠٠ ومحجوز ١٠٪ يقول ٧٠٬٠٠٠ بينما الدفتر ٢٧٬٠٠٠، لأن
الاعتماد يقيّد ذمة المورد بالصافي بعد المحجوز والخصم من المنبع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import Project, Subcontractor, SubcontractorContract
from .services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    reverse_subcontractor_certificate,
    subcontractor_ledger_outstanding,
    subcontractor_outstanding,
)
from .tests import make_approver, make_company

D = Decimal
YEAR = 2026


class LedgerOutstandingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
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
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع المقاول")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد مقاول الباطن",
            amount=D("100000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def _approved(self, amount="30000"):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D(amount),
            user=self.user,
        )
        return approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

    def test_ledger_outstanding_is_the_payable_balance_not_the_contract_remainder(self):
        self._approved()
        self.assertEqual(subcontractor_ledger_outstanding(self.company, self.contract), D("27000.00"))
        # الرقم التعاقدي باقٍ بمعناه (سقف الاعتماد)، والاثنان مقصود اختلافهما.
        self.assertEqual(subcontractor_outstanding(self.company, self.contract), D("70000.00"))

    def test_payment_reduces_the_ledger_outstanding(self):
        certificate = self._approved()
        create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 5, 20),
            amount=D("10000"),
            certificate=certificate,
            user=self.user,
        )
        self.assertEqual(subcontractor_ledger_outstanding(self.company, self.contract), D("17000.00"))

    def test_reversed_certificate_clears_the_ledger_outstanding(self):
        certificate = self._approved()
        reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        self.assertEqual(subcontractor_ledger_outstanding(self.company, self.contract), D("0.00"))

    def test_contract_without_documents_has_no_ledger_outstanding(self):
        self.assertEqual(subcontractor_ledger_outstanding(self.company, self.contract), D("0.00"))
