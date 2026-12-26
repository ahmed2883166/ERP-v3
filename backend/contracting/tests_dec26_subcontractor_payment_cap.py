"""سقف دفع شهادة مقاول الباطن = ذمة 2000 الدفترية، لا قيمة الأعمال وحدها.

الاعتماد يقيّد ذمة المورد = الأعمال + الضريبة − الخصم من المنبع − المحجوز
(services.approve_subcontractor_certificate). وكان سقف الدفع يحسب
`amount − certificate_paid_total`، أي قيمة الأعمال − (المدفوع + المحجوز)،
فيتجاهل الضريبة (فيمنع سداد ذمة قائمة ويترك رصيدًا عالقًا) والخصم من المنبع
(فيسمح بدفع زائد صامت فوق الذمة).

هذان التستين يفشلان على السقف القديم:
- الأول: شهادة 100,000 بضريبة 14% وخصم 3% ومحجوز 10% → ذمة 101,000؛
  دفع الذمة كاملة كان يُرفض «يتجاوز المتبقي (90,000)» فتبقى 11,000 عالقة.
- الثاني: شهادة 100,000 بلا ضريبة وخصم 3% ومحجوز 10% → ذمة 87,000؛
  دفع 90,000 كان يُقبل، فيُدفع 3,000 فوق الذمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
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


class SubcontractorPaymentCapTests(TestCase):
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
            amount=D("300000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع سقف الدفع")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=D("1000000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = get_account(self.company, "1200")
        settings_row.withholding_tax_account = get_account(self.company, "2100")
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

    def _approved(self, *, tax_rate, withholding_rate):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 5, 10),
            amount=D("100000"),
            user=self.user,
            tax_rate=D(tax_rate),
            withholding_rate=D(withholding_rate),
        )
        return approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

    def _pay(self, certificate, amount):
        return create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 6, 1),
            amount=D(amount),
            user=self.user,
            certificate=certificate,
        )

    def test_full_booked_liability_can_be_paid_and_closes_account_2000(self):
        """الذمة 101,000 = 100,000 + 14,000 − 3,000 − 10,000: تُسدد كاملة."""
        certificate = self._approved(tax_rate="14", withholding_rate="3")
        self.assertEqual(certificate.tax_amount, D("14000.00"))
        self.assertEqual(certificate.withholding_amount, D("3000.00"))
        self.assertEqual(certificate.retention_amount, D("10000.00"))
        self.assertEqual(gl(self.company, "2000"), D("-101000.00"))

        payment = self._pay(certificate, "101000")
        self.assertEqual(payment.amount, D("101000.00"))
        # لا رصيد عالق على ذمة المورد بعد سداد الذمة كاملة.
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
        self.assertEqual(gl(self.company, "1000"), D("199000.00"))

    def test_payment_above_the_booked_liability_is_refused(self):
        """الذمة 87,000 = 100,000 − 3,000 − 10,000: دفع 90,000 مرفوض، و87,000 يمر."""
        certificate = self._approved(tax_rate="0", withholding_rate="3")
        self.assertEqual(gl(self.company, "2000"), D("-87000.00"))

        with self.assertRaisesMessage(ValueError, "يتجاوز المتبقي من الشهادة"):
            self._pay(certificate, "90000")
        self.assertEqual(gl(self.company, "2000"), D("-87000.00"))

        self._pay(certificate, "87000")
        self.assertEqual(gl(self.company, "2000"), D("0.00"))

    def test_zero_rate_certificate_keeps_the_old_ceiling(self):
        """بلا ضريبة ولا خصم منبع: السقف 90,000 كما كان حرفيًا (لا تراجع)."""
        certificate = self._approved(tax_rate="0", withholding_rate="0")
        self.assertEqual(gl(self.company, "2000"), D("-90000.00"))
        with self.assertRaisesMessage(ValueError, "يتجاوز المتبقي من الشهادة"):
            self._pay(certificate, "90001")
        self._pay(certificate, "90000")
        self.assertEqual(gl(self.company, "2000"), D("0.00"))
