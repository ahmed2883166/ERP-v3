"""قائمة التدفقات النقدية لدورة مقاول الباطن عبر ثلاث فترات.

اعتماد شهادة (بلا نقد) في يناير، سداد الصافي في فبراير، صرف المحجوز في
مارس: كل فترة تُصنَّف تشغيلية صحيحة، وشرط «افتتاحي + صافي = ختامي» صفر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    release_subcontractor_retention,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from reports.services import cash_flow
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal
YEAR = 2026


class ContractingCashFlowCycleTests(TestCase):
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
        # تمويل في يناير نفسه: يظهر تمويليًا، ولا يمسّ التشغيلية.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=D("100000"),
            transaction_date=datetime.date(YEAR, 1, 5),
            description="تمويل الصندوق",
            # رأس مال (3000): تدفق تمويلي لا تشغيلي، فلا يختلط بالتشغيلية.
            counterpart_account=get_account(self.company, "3000"),
            created_by=self.user,
        )
        project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع التدفقات")
        subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=subcontractor,
            project=project,
            title="عقد التدفقات",
            amount=D("10000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def _period(self, month):
        start = datetime.date(YEAR, month, 1)
        end = datetime.date(YEAR, month, 28)
        return cash_flow(self.company, start, end)

    def test_three_periods_classify_correctly_and_balance(self):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 1, 20),
            amount=D("4000"),
            user=self.user,
        )
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        january = self._period(1)
        # الشهادة استحقاق بلا نقد: لا تشغيلية ولا استثمارية.
        self.assertEqual(january["operating"]["inflows"], "0.00")
        self.assertEqual(january["operating"]["outflows"], "0.00")
        self.assertEqual(january["financing"]["inflows"], "100000.00")
        self.assertEqual(january["check_difference"], "0.00")

        create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 2, 10),
            amount=D("3600"),
            certificate=certificate,
            user=self.user,
        )
        february = self._period(2)
        self.assertEqual(february["operating"]["outflows"], "3600.00")
        self.assertEqual(february["operating"]["net"], "-3600.00")
        self.assertEqual(february["investing"]["outflows"], "0.00")
        self.assertEqual(february["check_difference"], "0.00")

        release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=datetime.date(YEAR, 3, 10),
            amount=D("400"),
            user=self.user,
        )
        march = self._period(3)
        self.assertEqual(march["operating"]["outflows"], "400.00")
        self.assertEqual(march["check_difference"], "0.00")
