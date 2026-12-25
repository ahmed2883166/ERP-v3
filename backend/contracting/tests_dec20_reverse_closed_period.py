"""عكس دفعة مقاول باطن وصرف محجوزها بعد إقفال فترة الأصل (بند ٦٧).

العيب: كلا العكسين كانا يؤرخان قيد العكس بتاريخ المستند الأصلي، فبمجرد
إقفال فترة الأصل يصبح العكس مرفوضًا للأبد («الفترة مقفلة») — مستند
بلا أي مسار تصحيح. الإصلاح: العكس بتاريخ يوم العكس نفسه (كما في
``accounting.services.reverse_journal`` و``reverse_collection``)، ولا
يسبق تاريخ المستند الأصلي.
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
    reverse_subcontractor_payment,
    reverse_subcontractor_retention_release,
)
from contracting.tests import make_approver, make_company
from core.clock import today as clock_today
from core.models import Period
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal
YEAR = 2026


class ReverseAfterClosedPeriodTests(TestCase):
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
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع العكس")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد عكس",
            amount=D("10000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 3, 10),
            amount=D("10000"),
            user=self.user,
        )
        approve_subcontractor_certificate(self.certificate.pk, company=self.company, actor=self.approver)
        self.payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 3, 20),
            amount=D("9000"),
            retention_held=D("0"),
            certificate=self.certificate,
            user=self.user,
        )
        self.release = release_subcontractor_retention(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            release_date=datetime.date(YEAR, 4, 10),
            amount=D("1000"),
            user=self.user,
        )
        # إقفال مارس وأبريل: فترة الأصل مقفلة، وفترة اليوم مفتوحة.
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=datetime.date(YEAR, 4, 30),
            end_date__gte=datetime.date(YEAR, 3, 1),
        ).update(is_closed=True)
        self.today = clock_today()
        self.assertGreater(self.today, datetime.date(YEAR, 4, 30))

    def test_release_reversal_after_closed_period(self):
        release = reverse_subcontractor_retention_release(self.release.pk, company=self.company, actor=self.approver)
        self.assertEqual(release.status, release.Status.REVERSED)
        self.assertEqual(release.reversal_transaction.transaction_date, self.today)

    def test_payment_reversal_after_closed_period(self):
        reverse_subcontractor_retention_release(self.release.pk, company=self.company, actor=self.approver)
        payment = reverse_subcontractor_payment(self.payment.pk, company=self.company, actor=self.approver)
        self.assertEqual(payment.status, payment.Status.REVERSED)
        self.assertEqual(payment.reversal_transaction.transaction_date, self.today)
