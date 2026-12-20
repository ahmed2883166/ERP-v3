"""عكس شهادة أعمال معتمَدة (بند ٧١).

قبل هذا: الشهادة المعتمَدة نهائية — خطأ في المبلغ أو في العقد يترك تكلفة
مشروع (6300) وذمة (2000) ومحجوزًا (2300) إلى الأبد بلا مستند يصحّحها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from contracting.models import Project, Subcontractor, SubcontractorCertificate, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    reverse_subcontractor_certificate,
    subcontractor_retention_held,
)
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal
YEAR = 2026


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    debit = sum((row.debit for row in rows), D("0"))
    credit = sum((row.credit for row in rows), D("0"))
    return (debit - credit).quantize(D("0.01"))


class ReverseCertificateTests(TestCase):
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
            title="عقد عكس الشهادة",
            amount=D("1000000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _approved(self, amount="100000"):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D(amount),
            user=self.user,
        )
        return approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

    def test_reversal_clears_cost_payable_and_retention(self):
        certificate = self._approved()
        self.assertEqual(gl(self.company, "6300"), D("100000.00"))
        reversed_certificate = reverse_subcontractor_certificate(
            certificate.pk, company=self.company, actor=self.approver
        )
        reversed_certificate.refresh_from_db()
        self.assertEqual(reversed_certificate.status, SubcontractorCertificate.Status.REVERSED)
        self.assertEqual(gl(self.company, "6300"), D("0.00"))
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
        self.assertEqual(gl(self.company, "2300"), D("0.00"))
        self.assertEqual(subcontractor_retention_held(self.contract), D("0.00"))
        # السجل محفوظ: المبالغ كما هي والحالة وحدها تستبعدها من الحسابات.
        self.assertEqual(reversed_certificate.retention_amount, D("10000.00"))

    def test_reversal_is_exposed_on_the_api(self):
        certificate = self._approved()
        response = self.client.post(f"/api/contracting/subcontractor-certificates/{certificate.pk}/reverse/")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        certificate.refresh_from_db()
        self.assertEqual(certificate.status, SubcontractorCertificate.Status.REVERSED)

    def test_reversal_refused_when_a_payment_is_posted(self):
        certificate = self._approved()
        create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 5, 20),
            amount=D("90000"),
            certificate=certificate,
            user=self.user,
        )
        with self.assertRaisesMessage(ValueError, "اعكس الدفعات أولًا"):
            reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)


    def test_reversal_is_excluded_from_every_aggregation(self):
        """كل تجميع للمبالغ المحجوزة/المعتمدة يستبعد المعكوسة (قرار main)."""
        from contracting.services import project_cost_report

        certificate = self._approved()
        before = project_cost_report(self.project)
        self.assertEqual(before["subcontractor_certified"], D("100000.00"))
        reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        after = project_cost_report(self.project)
        self.assertEqual(after["subcontractor_certified"], D("0.00"))
        self.assertEqual(after["subcontractor_cost"], D("0.00"))
        self.assertEqual(after["total_cost"], before["total_cost"] - D("100000.00"))

    def test_reversal_refused_when_the_reversal_day_is_closed(self):
        """reverse_journal بتاريخ يوم العكس: فترة مقفلة ترفض، ولا تنقل التاريخ بصمت."""
        from core.clock import today as clock_today
        from core.models import Period

        certificate = self._approved()
        today = clock_today()
        Period.objects.filter(
            fiscal_year__company=self.company, start_date__lte=today, end_date__gte=today
        ).update(is_closed=True)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        certificate.refresh_from_db()
        self.assertEqual(certificate.status, SubcontractorCertificate.Status.APPROVED)
        self.assertEqual(gl(self.company, "6300"), D("100000.00"))

    def test_reversal_never_moves_to_the_next_open_period(self):
        """شهر مقفول والتالي مفتوح: العكس يُرفض ولا يُرحَّل في الشهر التالي بصمت."""
        from accounting.models import JournalEntry
        from core.clock import today as clock_today
        from core.models import Period

        certificate = self._approved()
        # سنة تالية مفتوحة: لو الكود بينقل العكس، هيلاقي مكان يرحّل فيه.
        create_fiscal_year(self.company, YEAR + 1)
        today = clock_today()
        current = Period.objects.get(
            fiscal_year__company=self.company, start_date__lte=today, end_date__gte=today
        )
        current.is_closed = True
        current.save(update_fields=["is_closed"])
        next_period = (
            Period.objects.filter(fiscal_year__company=self.company, start_date__gt=today)
            .order_by("start_date")
            .first()
        )
        self.assertIsNotNone(next_period)
        self.assertFalse(next_period.is_closed)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        certificate.refresh_from_db()
        self.assertEqual(certificate.status, SubcontractorCertificate.Status.APPROVED)
        self.assertEqual(gl(self.company, "6300"), D("100000.00"))
        # لا قيد عكس أُنشئ في أي فترة (لا في المقفلة ولا في التالية).
        self.assertFalse(
            JournalEntry.objects.filter(reversal_of=certificate.journal_entry, company=self.company).exists()
        )

    def test_reversal_refused_for_draft_and_for_second_reversal(self):
        draft = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D("1000"),
            user=self.user,
        )
        with self.assertRaisesMessage(ValueError, "لا توجد شهادة معتمَدة لعكسها"):
            reverse_subcontractor_certificate(draft.pk, company=self.company, actor=self.approver)
        certificate = self._approved()
        reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        with self.assertRaisesMessage(ValueError, "لا توجد شهادة معتمَدة لعكسها"):
            reverse_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
