"""تقرير التزامات مقاولي الباطن: رقم الدفتر لا رقم العقد.

البند 187/231: التقرير كان يعرض المستحق = قيمة العقد − المعتمَد (رقم
تعاقدي)، بينما دفتر 2000 يحمل الصافي بعد المحجوز والضريبة والمدفوعات.
بعقد 100,000 وشهادة معتمدة 30,000 بمحجوز 10%: التعاقدي 70,000 والدفتر
27,000. التقرير الآن يعرض العمودين والفرق صريحًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import approve_subcontractor_certificate, create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from reports.services import subcontractor_payables_report

D = Decimal
YEAR = 2026


class SubcontractorPayablesLedgerColumnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع باطن")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=D("100000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def test_report_shows_ledger_payable_and_the_difference(self):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 3, 10),
            amount=D("30000"),
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

        report = subcontractor_payables_report(self.company)
        row = next(r for r in report["rows"] if str(r["contract_id"]) == str(self.contract.pk))

        # التعاقدي: 100,000 − 30,000 معتمَد
        self.assertEqual(row["outstanding"], "70000.00")
        # الدفتري: 30,000 معتمَد − 3,000 محجوز 10%
        self.assertEqual(row["ledger_payable"], "27000.00")
        self.assertEqual(row["difference"], "43000.00")
        self.assertEqual(report["total_ledger_payable"], "27000.00")
        self.assertEqual(report["total_difference"], "43000.00")

    def test_fully_certified_contract_has_zero_ledger_balance(self):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 3, 10),
            amount=D("100000"),
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

        report = subcontractor_payables_report(self.company)
        row = next(r for r in report["rows"] if str(r["contract_id"]) == str(self.contract.pk))

        self.assertEqual(row["outstanding"], "0.00")
        self.assertEqual(row["ledger_payable"], "90000.00")
        self.assertEqual(row["difference"], "-90000.00")
